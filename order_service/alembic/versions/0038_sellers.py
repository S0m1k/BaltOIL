"""Продавцы (наши организации): sellers + seller_id в заявках/документах/договорах.

Revision ID: 0038_sellers
Revises: 0037_order_manual_price

08.12.2026, Ирина: «добавить ещё одну организацию (нашу), и чтобы при создании
заявки можно было выбирать, от какой организации заявка; нумерация счетов и
договоров для новой организации с нуля; номер договора — номер-год (005-26)».

Что делает:
1. Таблица sellers (id, code, title, is_default, is_active, contract_number_style)
   + частичный уникальный индекс «ровно один is_default».
2. Продавец по умолчанию code='LIDER', стиль 'seq_slash_month' ("058/06") —
   создаётся, если его ещё нет; берёт название из последней версии реквизитов.
3. seller_id (FK, NOT NULL) в legal_entities / orders / documents / contracts;
   бэкфилл — продавец по умолчанию. Идемпотентно (IF NOT EXISTS, UPDATE ... WHERE
   seller_id IS NULL).
4. Уникальность номеров теперь в пределах продавца: глобальные UNIQUE на
   documents.doc_number и contracts.contract_number заменены на
   (seller_id, номер) — у второй организации «0001» не должен сталкиваться с
   историческими номерами. Обычные индексы по номеру остались.
5. Колонки ключей счётчиков расширены (doc_number_counters.prefix_key 16→40,
   contract_month_counters.month_key 7→32): у не-исторических продавцов ключ
   с префиксом кода. Счётчики продавца по умолчанию НЕ трогаются.
6. 09.12.2026, Ирина: глазик в тарифах убран (видимость — только в справочнике
   топлива, fuel_types.is_active): tariff_fuel_prices.is_hidden сбрасывается в
   false, чтобы старые «скрытые» строки не прятали цены. Колонка остаётся.

Downgrade: возвращает глобальные UNIQUE и убирает seller_id/sellers, но ТОЛЬКО
если все заявки/документы/договоры у продавца по умолчанию — иначе падает с
понятным сообщением (данные второго продавца потерять нельзя). Флаг is_hidden
не восстанавливается (прежние значения не сохранялись).
"""
from alembic import op

revision = "0038_sellers"
down_revision = "0037_order_manual_price"
branch_labels = None
depends_on = None

_SELLER_TABLES = ("legal_entities", "orders", "documents", "contracts")


def _drop_single_column_uniques(table: str, column: str) -> str:
    """SQL: удалить все UNIQUE-констрейнты и уникальные индексы ровно на одной колонке."""
    return f"""
    DO $$
    DECLARE r record;
    BEGIN
        FOR r IN
            SELECT c.conname
              FROM pg_constraint c
             WHERE c.conrelid = '{table}'::regclass AND c.contype = 'u'
               AND c.conkey = ARRAY[(SELECT attnum FROM pg_attribute
                                      WHERE attrelid = '{table}'::regclass AND attname = '{column}')]
        LOOP
            EXECUTE format('ALTER TABLE {table} DROP CONSTRAINT %I', r.conname);
        END LOOP;
        FOR r IN
            SELECT i.indexrelid::regclass::text AS idx
              FROM pg_index i
             WHERE i.indrelid = '{table}'::regclass AND i.indisunique
               AND NOT i.indisprimary
               AND i.indnatts = 1
               AND i.indkey[0] = (SELECT attnum FROM pg_attribute
                                   WHERE attrelid = '{table}'::regclass AND attname = '{column}')
               AND NOT EXISTS (SELECT 1 FROM pg_constraint c WHERE c.conindid = i.indexrelid)
        LOOP
            EXECUTE 'DROP INDEX ' || r.idx;
        END LOOP;
    END $$;
    """


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS sellers (
            id UUID PRIMARY KEY,
            code VARCHAR(12) NOT NULL UNIQUE,
            title VARCHAR(255) NOT NULL,
            is_default BOOLEAN NOT NULL DEFAULT false,
            is_active BOOLEAN NOT NULL DEFAULT true,
            contract_number_style VARCHAR(24) NOT NULL DEFAULT 'seq_slash_month',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sellers_single_default "
        "ON sellers (is_default) WHERE is_default"
    )
    # Продавец по умолчанию — историческая организация (ООО «Лидер Диз»); счётчики не трогаем.
    op.execute("""
        INSERT INTO sellers (id, code, title, is_default, is_active, contract_number_style)
        SELECT gen_random_uuid(), 'LIDER',
               COALESCE((SELECT COALESCE(short_name, name) FROM legal_entities
                          ORDER BY effective_from DESC LIMIT 1), 'СЗТК'),
               true, true, 'seq_slash_month'
         WHERE NOT EXISTS (SELECT 1 FROM sellers WHERE is_default)
           AND NOT EXISTS (SELECT 1 FROM sellers WHERE code = 'LIDER')
    """)

    for table in _SELLER_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS seller_id UUID")
        op.execute(
            f"UPDATE {table} SET seller_id = (SELECT id FROM sellers WHERE is_default) "
            f"WHERE seller_id IS NULL"
        )
        op.execute(f"ALTER TABLE {table} ALTER COLUMN seller_id SET NOT NULL")
        op.execute(f"""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_{table}_seller_id') THEN
                    ALTER TABLE {table} ADD CONSTRAINT fk_{table}_seller_id
                        FOREIGN KEY (seller_id) REFERENCES sellers (id);
                END IF;
            END $$;
        """)
        op.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_seller_id ON {table} (seller_id)")

    # Номера уникальны в пределах продавца, а не глобально.
    op.execute(_drop_single_column_uniques("documents", "doc_number"))
    op.execute("CREATE INDEX IF NOT EXISTS ix_documents_doc_number ON documents (doc_number)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_seller_doc_number "
        "ON documents (seller_id, doc_number)"
    )
    op.execute(_drop_single_column_uniques("contracts", "contract_number"))
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_contract_number ON contracts (contract_number)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_contracts_seller_contract_number "
        "ON contracts (seller_id, contract_number)"
    )

    op.execute("ALTER TABLE doc_number_counters ALTER COLUMN prefix_key TYPE VARCHAR(40)")
    op.execute("ALTER TABLE contract_month_counters ALTER COLUMN month_key TYPE VARCHAR(32)")

    # 09.12.2026: глазик в тарифах убран — прежние «скрытые» строки больше не прячут цены.
    op.execute("UPDATE tariff_fuel_prices SET is_hidden = false WHERE is_hidden")


def downgrade() -> None:
    op.execute("""
        DO $$
        DECLARE n bigint;
        BEGIN
            SELECT (SELECT count(*) FROM orders WHERE seller_id NOT IN (SELECT id FROM sellers WHERE is_default))
                 + (SELECT count(*) FROM documents WHERE seller_id NOT IN (SELECT id FROM sellers WHERE is_default))
                 + (SELECT count(*) FROM contracts WHERE seller_id NOT IN (SELECT id FROM sellers WHERE is_default))
              INTO n;
            IF n > 0 THEN
                RAISE EXCEPTION
                    'Downgrade 0038 невозможен: % заявок/документов/договоров принадлежат не-основному продавцу. Перенесите или удалите их вручную.', n;
            END IF;
        END $$;
    """)
    # Реквизиты других продавцов — иначе get_active вернул бы чужие.
    op.execute(
        "DELETE FROM legal_entities WHERE seller_id NOT IN (SELECT id FROM sellers WHERE is_default)"
    )
    # Ключи счётчиков не-основных продавцов не помещаются в прежние колонки.
    op.execute("DELETE FROM doc_number_counters WHERE prefix_key LIKE '%:%' OR length(prefix_key) > 16")
    op.execute("DELETE FROM contract_month_counters WHERE month_key LIKE '%:%' OR length(month_key) > 7")
    op.execute("DELETE FROM order_kind_counters WHERE kind LIKE '%:%'")
    op.execute("ALTER TABLE doc_number_counters ALTER COLUMN prefix_key TYPE VARCHAR(16)")
    op.execute("ALTER TABLE contract_month_counters ALTER COLUMN month_key TYPE VARCHAR(7)")

    op.execute("DROP INDEX IF EXISTS uq_contracts_seller_contract_number")
    op.execute("DROP INDEX IF EXISTS ix_contracts_contract_number")
    op.execute(
        "ALTER TABLE contracts ADD CONSTRAINT contracts_contract_number_key UNIQUE (contract_number)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_contracts_contract_number ON contracts (contract_number)")
    op.execute("DROP INDEX IF EXISTS uq_documents_seller_doc_number")
    op.execute("DROP INDEX IF EXISTS ix_documents_doc_number")
    op.execute(
        "ALTER TABLE documents ADD CONSTRAINT documents_doc_number_key UNIQUE (doc_number)"
    )

    for table in _SELLER_TABLES:
        op.execute(f"DROP INDEX IF EXISTS ix_{table}_seller_id")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS fk_{table}_seller_id")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS seller_id")
    op.execute("DROP INDEX IF EXISTS uq_sellers_single_default")
    op.execute("DROP TABLE IF EXISTS sellers")
    # tariff_fuel_prices.is_hidden: прежние значения не сохранялись — no-op.
