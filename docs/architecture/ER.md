# ER-диаграмма СЗТК — физический уровень (как есть)

> Сгенерировано из SQLAlchemy-моделей `origin/master` @ `aca1c92` (11.12.2026),
> скрипт снимает `Base.metadata` каждого сервиса. Итого: **45 таблиц, 525 колонок, 6 БД**.
> Расхождение модели и реальной схемы возможно там, где миграция правила БД руками
> (частичные индексы, CHECK, server_default) — их здесь нет. Для сверки с продом:
> `pg_dump --schema-only` по каждой БД.

## Как читать

- Каждый сервис — **своя БД** в одном инстансе PostgreSQL 16 (`postgres-init/01-create-databases.sh`).
  Внешних ключей между БД нет и быть не может.
- `PK` / `FK` / `UK` — первичный, внешний (физический, в той же БД), уникальный ключ.
- Подпись `null` / `not null` — nullability. `-> auth.users` — **логическая** ссылка в другую БД
  (UUID без FK, целостность держит код через internal HTTP API).
- Типы приведены к виду PostgreSQL; `numeric(12_2)` = `numeric(12,2)` (запятая недопустима в Mermaid).
- Связи: `||--o{` — обязательный FK «один-ко-многим», `|o--o{` — необязательный FK, `--o|` — один-к-одному.

## baltoil (auth) — `auth_service`

Пользователи, клиенты, организации-покупатели, токены. Таблиц: 7.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `audit_logs` | Лог всех значимых действий в системе. | 9 | — |
| `client_profiles` | — | 36 | — |
| `organization_files` | Файл организации (карточка реквизитов Word/PDF и т. п., CRM-63). | 8 | — |
| `organization_members` | Членство пользователя в организации (m2m с ролью). | 7 | — |
| `organizations` | Организация (юрлицо), от имени которой клиент делает заявки. | 31 | — |
| `refresh_tokens` | — | 10 | — |
| `users` | — | 16 | — |

```mermaid
erDiagram
    audit_logs {
        uuid id PK "not null"
        uuid actor_id FK "null"
        varchar(100) action "not null"
        varchar(100) entity_type "null"
        varchar(255) entity_id "null, -> полиморфная ссылка (тип в соседней колонке)"
        jsonb details "null"
        varchar(45) ip_address "null"
        text user_agent "null"
        timestamptz created_at "not null"
    }
    client_profiles {
        uuid id PK "not null"
        uuid user_id FK,UK "not null"
        clienttype client_type "not null"
        text delivery_address "null"
        text notes "null"
        varchar(10) passport_series "null"
        varchar(20) passport_number "null"
        varchar(500) company_name "null"
        varchar(12) inn "null"
        varchar(9) kpp "null"
        varchar(15) ogrn "null"
        text legal_address "null"
        varchar(20) bank_account "null"
        varchar(255) bank_name "null"
        varchar(9) bik "null"
        varchar(20) correspondent_account "null"
        varchar(100) contract_number "null"
        boolean credit_allowed "not null"
        boolean messenger_blocked "not null"
        boolean chats_only "not null"
        boolean is_one_off "not null"
        varchar(20) okved "null"
        varchar(10) okpo "null"
        varchar(11) okato "null"
        varchar(30) fns_status "null"
        varchar(255) director_name "null"
        varchar(11) swift "null"
        varchar(255) billing_email "null"
        timestamptz fns_last_sync_at "null"
        uuid tariff_id "null, -> orders.tariffs"
        numeric(12_2) credit_limit "null"
        integer client_number UK "not null"
        numeric(5_3) fuel_coefficient "not null"
        numeric(5_3) delivery_coefficient "not null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    organization_files {
        uuid id PK "not null"
        uuid organization_id FK "not null"
        varchar(255) filename "not null"
        varchar(120) content_type "not null"
        integer size "not null"
        bytea content "not null"
        uuid uploaded_by_id "null, -> auth.users"
        timestamptz created_at "not null"
    }
    organization_members {
        uuid id PK "not null"
        uuid organization_id FK "not null"
        uuid user_id FK "null"
        varchar(20) invite_phone "null"
        memberrole member_role "not null"
        memberstatus status "not null"
        timestamptz created_at "not null"
    }
    organizations {
        uuid id PK "not null"
        integer org_number UK "not null"
        varchar(500) company_name "not null"
        varchar(12) inn "null"
        varchar(9) kpp "null"
        varchar(15) ogrn "null"
        text legal_address "null"
        text delivery_address "null"
        varchar(255) bank_name "null"
        varchar(9) bik "null"
        varchar(20) bank_account "null"
        varchar(20) correspondent_account "null"
        varchar(11) swift "null"
        varchar(100) contract_number "null"
        varchar(255) billing_email "null"
        text manager_comment "null"
        varchar(20) okved "null"
        varchar(10) okpo "null"
        varchar(11) okato "null"
        varchar(30) fns_status "null"
        varchar(255) director_name "null"
        timestamptz fns_last_sync_at "null"
        uuid tariff_id "null, -> orders.tariffs"
        boolean credit_allowed "not null"
        boolean no_contract "not null"
        numeric(12_2) credit_limit "null"
        numeric(5_3) fuel_coefficient "not null"
        numeric(5_3) delivery_coefficient "not null"
        boolean is_archived "not null"
        timestamptz archived_at "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    refresh_tokens {
        uuid id PK "not null"
        uuid user_id FK "not null"
        varchar(255) token_hash UK "not null"
        boolean is_revoked "not null"
        timestamptz revoked_at "null"
        uuid rotated_to_id "null, -> auth.refresh_tokens"
        timestamptz expires_at "not null"
        varchar(500) user_agent "null"
        varchar(45) ip_address "null"
        timestamptz created_at "not null"
    }
    users {
        uuid id PK "not null"
        varchar(255) email UK "null"
        varchar(20) phone UK "null"
        varchar(255) hashed_password "not null"
        boolean password_set "not null"
        userrole role "not null"
        varchar(255) full_name "not null"
        varchar(4) passport_series "null"
        varchar(6) passport_number "null"
        varchar(255) passport_issued_by "null"
        date passport_issued_at "null"
        boolean is_active "not null"
        boolean is_archived "not null"
        timestamptz archived_at "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    organizations ||--o{ organization_files : "organization_id"
    organizations ||--o{ organization_members : "organization_id"
    users |o--o{ audit_logs : "actor_id"
    users |o--o{ organization_members : "user_id"
    users ||--o{ refresh_tokens : "user_id"
    users ||--o| client_profiles : "user_id"
```

## baltoil_orders — `order_service`

Заявки, тарифы, документы, договоры, платежи, продавец, перевозки. Таблиц: 21.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `client_objects` | Сохранённый объект доставки клиента. | 12 | UNIQUE(client_id, delivery_address) |
| `contract_month_counters` | Атомарный счётчик номеров договоров по месяцам. | 2 | — |
| `contracts` | Договор поставки нефтепродуктов между продавцом и клиентом. | 13 | — |
| `doc_number_counters` | Атомарный счётчик номеров документов по (префикс, год). | 2 | — |
| `documents` | Документ (счёт, УПД, ТТН), привязанный к заявке. | 15 | — |
| `fuel_types` | Каталог видов топлива — источник истины для всех сервисов. | 5 | — |
| `idempotency_keys` | Stores processed idempotency keys for mobile offline-outbox dedup. | 5 | — |
| `legal_entities` | Реквизиты юридического лица (продавца). | 24 | — |
| `order_audit_logs` | CRM-44: журнал действий по заявке — кто и что сделал. | 9 | — |
| `order_kind_counters` | Счётчик номеров заявок по виду (individual/company/ttn_l). | 2 | — |
| `order_status_logs` | Полная история смены статусов заявки. | 8 | — |
| `orders` | — | 41 | — |
| `payments` | — | 13 | — |
| `tariff_fuel_prices` | — | 5 | UNIQUE(tariff_id, fuel_type) |
| `tariff_price_history` | Журнал изменений цен тарифа (CRM-32): кто, когда, топливо, было → стало. | 9 | — |
| `tariff_volume_tiers` | — | 4 | UNIQUE(tariff_id, min_volume) |
| `tariffs` | — | 14 | — |
| `transport_bases` | Нефтебаза: название + стоимость доставки по умолчанию. | 7 | — |
| `transport_client_addresses` | Один из адресов объекта клиента (их может быть несколько). | 6 | — |
| `transport_client_objects` | Объект клиента: организация-объект с договором-файлом и адресами. | 10 | — |
| `transport_details` | Детали заявки на перевозку — 1:1 к orders (order_kind='transport'). | 24 | — |

```mermaid
erDiagram
    client_objects {
        uuid id PK "not null"
        uuid client_id "not null, -> auth.users"
        uuid organization_id "null, -> auth.organizations"
        varchar(120) name "null"
        varchar(120) contact_person_name "null"
        varchar(20) contact_person_phone "null"
        text delivery_address "not null"
        numeric(10_7) delivery_lat "null"
        numeric(10_7) delivery_lon "null"
        uuid created_by_id "null, -> auth.users"
        timestamp created_at "not null"
        timestamp updated_at "not null"
    }
    contract_month_counters {
        varchar(7) month_key PK "not null"
        integer last_seq "not null"
    }
    contracts {
        uuid id PK "not null"
        uuid client_id "not null, -> auth.users"
        uuid organization_id "null, -> auth.organizations"
        varchar(20) contract_number UK "not null"
        jsonb seller_snapshot "not null"
        jsonb buyer_snapshot "not null"
        date signed_at "null"
        date effective_until "null"
        contractstatus status "not null"
        text file_path "null"
        uuid created_by_id "null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    doc_number_counters {
        varchar(16) prefix_key PK "not null"
        integer last_seq "not null"
    }
    documents {
        uuid id PK "not null"
        uuid order_id FK "not null"
        documenttype doc_type "not null"
        varchar(50) doc_number UK "not null"
        varchar(120) display_name "null"
        documentstatus status "not null"
        jsonb seller_snapshot "not null"
        jsonb buyer_snapshot "not null"
        timestamptz issued_at "null"
        float total_amount "null"
        float volume "null"
        text file_path "null"
        uuid created_by_id "not null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    fuel_types {
        varchar(50) code PK "not null"
        varchar(100) label "not null"
        boolean is_winter "not null"
        integer sort_order "not null"
        boolean is_active "not null"
    }
    idempotency_keys {
        varchar(64) key PK "not null"
        varchar(64) operation "not null"
        uuid order_id "null, -> orders.orders"
        uuid payment_id "null, -> orders.payments"
        timestamptz created_at "not null"
    }
    legal_entities {
        uuid id PK "not null"
        varchar(255) name "not null"
        varchar(100) short_name "null"
        varchar(12) inn "not null"
        varchar(9) kpp "null"
        varchar(15) ogrn "null"
        varchar(10) okpo "null"
        varchar(255) bank_name "null"
        varchar(9) bik "null"
        varchar(20) checking_account "null"
        varchar(20) correspondent_account "null"
        text legal_address "null"
        text actual_address "null"
        varchar(20) phone "null"
        varchar(255) email "null"
        varchar(255) director_name "null"
        varchar(100) director_title "null"
        integer vat_rate "not null"
        uuid created_by_id "null, -> auth.users"
        timestamptz effective_from "not null"
        timestamptz effective_to "null"
        boolean is_active "not null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    order_audit_logs {
        uuid id PK "not null"
        uuid order_id FK "not null"
        uuid actor_id "null, -> auth.users"
        varchar(20) actor_role "null"
        varchar(40) action "not null"
        varchar(40) field "null"
        text old_value "null"
        text new_value "null"
        timestamptz created_at "not null"
    }
    order_kind_counters {
        varchar(40) kind PK "not null"
        bigint last_seq "not null"
    }
    order_status_logs {
        uuid id PK "not null"
        uuid order_id FK "not null"
        orderstatus from_status "null"
        orderstatus to_status "not null"
        uuid changed_by_id "null, -> auth.users"
        varchar changed_by_role "null"
        text comment "null"
        timestamptz created_at "not null"
    }
    orders {
        uuid id PK "not null"
        varchar(30) order_number UK "not null"
        orderkind order_kind "not null"
        uuid client_id "not null, -> auth.users"
        varchar(50) fuel_type "not null"
        numeric(10_2) volume_requested "not null"
        numeric(10_2) volume_delivered "null"
        text delivery_address "not null"
        timestamptz desired_date "null"
        varchar(120) contact_person_name "null"
        varchar(20) contact_person_phone "null"
        text ttn_number "null"
        varchar(20) ttn_kind "null"
        boolean pending_driver_ack "not null"
        jsonb pending_changed_fields "null"
        paymenttype payment_type "not null"
        numeric(12_2) expected_amount "null"
        numeric(12_2) final_amount "null"
        boolean trade_credit_contract_signed "not null"
        orderstatus status "not null"
        uuid organization_id "null, -> auth.organizations"
        uuid manager_id "null, -> auth.users"
        uuid driver_id "null, -> auth.users"
        numeric(10_7) delivery_lat "null"
        numeric(10_7) delivery_lon "null"
        uuid delivery_zone_id "null, -> delivery.delivery_zones"
        varchar(120) delivery_zone_name "null"
        numeric(12_2) delivery_cost "null"
        boolean delivery_cost_is_manual "not null"
        numeric(12_4) manual_price_per_liter "null"
        text client_comment "null"
        text manager_comment "null"
        text accounting_comment "null"
        text rejection_reason "null"
        varchar(20) payment_status "not null"
        boolean allow_delivery_unpaid "not null"
        varchar(10) shipment_override "null"
        timestamptz driver_comment_ack_at "null"
        boolean is_archived "not null"
        timestamptz archived_at "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    payments {
        uuid id PK "not null"
        uuid order_id FK "not null"
        uuid client_id "not null, -> auth.users"
        paymentkind kind "not null"
        paymentstatus status "not null"
        paymentmethod method "null"
        numeric(14_2) amount "not null"
        varchar(50) invoice_number UK "null"
        timestamptz paid_at "null"
        text notes "null"
        uuid created_by_id "not null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    tariff_fuel_prices {
        uuid id PK "not null"
        uuid tariff_id FK "not null"
        varchar(30) fuel_type "not null"
        numeric(10_4) price_per_liter "null"
        boolean is_hidden "not null"
    }
    tariff_price_history {
        uuid id PK "not null"
        uuid tariff_id FK "not null"
        varchar(30) fuel_type "not null"
        varchar(20) change_kind "not null"
        numeric(10_4) old_price "null"
        numeric(10_4) new_price "null"
        uuid changed_by_id "null, -> auth.users"
        varchar(20) changed_by_role "null"
        timestamptz changed_at "not null"
    }
    tariff_volume_tiers {
        uuid id PK "not null"
        uuid tariff_id FK "not null"
        numeric(10_2) min_volume "not null"
        numeric(5_2) discount_pct "not null"
    }
    tariffs {
        uuid id PK "not null"
        varchar(120) name UK "not null"
        boolean is_default "not null"
        text description "null"
        numeric(12_2) base_delivery_cost "not null"
        varchar(20) client_type "null"
        uuid base_tariff_id FK "null"
        varchar(10) formula_type "null"
        numeric(10_4) formula_value "null"
        numeric(6_2) formula_round_to "null"
        boolean is_archived "not null"
        uuid created_by_id "null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    transport_bases {
        uuid id PK "not null"
        varchar(200) name "not null"
        numeric(12_2) default_delivery_cost "null"
        boolean is_active "not null"
        uuid created_by_id "null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    transport_client_addresses {
        uuid id PK "not null"
        uuid object_id FK "not null"
        varchar(200) name "null"
        text address "not null"
        integer sort_order "not null"
        timestamptz created_at "not null"
    }
    transport_client_objects {
        uuid id PK "not null"
        varchar(200) name "not null"
        varchar(12) inn "null"
        uuid client_id "null, -> auth.users"
        text contract_file_path "null"
        text contract_file_name "null"
        boolean is_active "not null"
        uuid created_by_id "null, -> auth.users"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    transport_details {
        uuid order_id PK,FK "not null"
        varchar(20) transport_type "not null"
        uuid client_object_id "null, -> orders.transport_client_objects"
        varchar(20) route_from_kind "null"
        uuid route_from_id "null, -> orders.transport_bases / transport_client_addresses"
        text route_from_text "null"
        varchar(20) route_to_kind "null"
        uuid route_to_id "null, -> orders.transport_bases / transport_client_addresses"
        text route_to_text "null"
        jsonb waypoints "null"
        numeric(14_3) amount_kg "null"
        numeric(14_3) amount_l "null"
        text desired_date_text "null"
        numeric(14_4) price_per_kg "null"
        numeric(14_4) price_per_l "null"
        numeric(10_4) density "null"
        numeric(14_2) total_amount "null"
        jsonb supplier_payments "null"
        numeric(14_2) delivery_price "null"
        boolean delivery_paid "not null"
        numeric(14_2) driver_payment_amount "null"
        numeric(6_2) driver_payment_percent "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    orders ||--o{ documents : "order_id"
    orders ||--o{ order_audit_logs : "order_id"
    orders ||--o{ order_status_logs : "order_id"
    orders ||--o{ payments : "order_id"
    orders ||--o| transport_details : "order_id"
    tariffs |o--o{ tariffs : "base_tariff_id"
    tariffs ||--o{ tariff_fuel_prices : "tariff_id"
    tariffs ||--o{ tariff_price_history : "tariff_id"
    tariffs ||--o{ tariff_volume_tiers : "tariff_id"
    transport_client_objects ||--o{ transport_client_addresses : "object_id"
```

## baltoil_delivery — `delivery_service`

Рейсы, машины, склад/ёмкости, зоны доставки, GPS. Таблиц: 9.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `delivery_zones` | — | 7 | — |
| `fuel_stock` | Текущий остаток топлива на складе по каждому виду. | 3 | — |
| `fuel_tanks` | — | 8 | — |
| `fuel_transactions` | Операция прихода или расхода топлива. | 18 | — |
| `gps_devices` | Трекер: номер устройства из прошивки + токен доступа. | 17 | — |
| `gps_positions` | Одна принятая точка. Хранится месяц, потом чистится фоновой задачей. | 10 | idx(vehicle_id, recorded_at); idx(device_id, recorded_at) |
| `tank_transactions` | — | 13 | — |
| `trips` | Рейс водителя — одна поездка по одной заявке. | 20 | — |
| `vehicles` | Автотопливозаправщик (бензовоз). | 11 | — |

```mermaid
erDiagram
    delivery_zones {
        uuid id PK "not null"
        varchar(120) name "not null"
        jsonb polygon "not null"
        numeric(6_3) cost_coefficient "not null"
        numeric(12_2) delivery_price "null"
        boolean is_active "not null"
        timestamptz created_at "not null"
    }
    fuel_stock {
        varchar(50) fuel_type PK "not null"
        numeric(12_2) current_volume "not null"
        timestamptz last_updated "not null"
    }
    fuel_tanks {
        uuid id PK "not null"
        varchar(100) name "not null"
        varchar(50) fuel_type "not null"
        numeric(12_2) current_volume "not null"
        numeric(10_0) counter "not null"
        boolean is_active "not null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    fuel_transactions {
        uuid id PK "not null"
        transactiontype type "not null"
        varchar(50) fuel_type "not null"
        numeric(12_2) volume "not null"
        timestamptz transaction_date "not null"
        uuid trip_id "null, -> delivery.trips"
        uuid order_id "null, -> orders.orders"
        varchar(30) order_number "null"
        uuid client_id "null, -> auth.users"
        varchar(255) client_name "null"
        uuid driver_id "null, -> auth.users"
        varchar(255) driver_name "null"
        varchar(255) supplier_name "null"
        varchar(100) invoice_number "null"
        varchar(20) expense_kind "null"
        text notes "null"
        uuid created_by_id "not null, -> auth.users"
        timestamptz created_at "not null"
    }
    gps_devices {
        uuid id PK "not null"
        varchar(32) device_number UK "not null"
        varchar(64) token_hash "null"
        boolean auto_registered "not null"
        varchar(120) label "null"
        varchar(20) sim_phone "null"
        uuid vehicle_id FK "null"
        boolean is_active "not null"
        text notes "null"
        timestamptz last_seen_at "null"
        timestamptz last_fix_at "null"
        numeric(9_6) last_lat "null"
        numeric(9_6) last_lon "null"
        smallint last_sats "null"
        numeric(6_1) last_speed_kmh "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    gps_positions {
        bigint id PK "not null"
        uuid device_id FK "not null"
        uuid vehicle_id FK "null"
        timestamptz recorded_at "not null"
        timestamptz received_at "not null"
        numeric(9_6) lat "not null"
        numeric(9_6) lon "not null"
        smallint sats "not null"
        smallint accuracy_m "null"
        numeric(6_1) speed_kmh "null"
    }
    tank_transactions {
        uuid id PK "not null"
        uuid tank_id FK "not null"
        tanktxkind kind "not null"
        numeric(12_2) volume "not null"
        numeric(10_0) counter_before "null"
        numeric(10_0) counter_after "null"
        uuid order_id "null, -> orders.orders"
        varchar(30) order_number "null"
        uuid peer_tank_id "null, -> delivery.fuel_tanks"
        uuid actor_id "not null, -> auth.users"
        varchar(255) actor_name "null"
        text notes "null"
        timestamptz created_at "not null"
    }
    trips {
        uuid id PK "not null"
        uuid order_id "not null, -> orders.orders"
        uuid driver_id "not null, -> auth.users"
        uuid vehicle_id FK "null"
        tripstatus status "not null"
        numeric(10_2) volume_planned "not null"
        numeric(10_2) volume_actual "null"
        timestamptz departed_at "null"
        timestamptz arrived_at "null"
        text delivery_address "null"
        text driver_notes "null"
        varchar(50) inv_fuel_type "null"
        varchar(30) inv_order_number "null"
        uuid inv_client_id "null, -> auth.users"
        varchar(255) inv_client_name "null"
        varchar(255) inv_driver_name "null"
        boolean is_archived "not null"
        timestamptz archived_at "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    vehicles {
        uuid id PK "not null"
        varchar(20) plate_number UK "not null"
        varchar(255) model "not null"
        numeric(10_2) capacity_liters "not null"
        uuid assigned_driver_id "null, -> auth.users"
        text notes "null"
        boolean is_active "not null"
        boolean is_archived "not null"
        timestamptz archived_at "null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    fuel_tanks ||--o{ tank_transactions : "tank_id"
    gps_devices ||--o{ gps_positions : "device_id"
    vehicles |o--o{ gps_devices : "vehicle_id"
    vehicles |o--o{ gps_positions : "vehicle_id"
    vehicles |o--o{ trips : "vehicle_id"
```

## baltoil_chat — `chat_service`

Чаты, участники, сообщения. Таблиц: 3.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `conversation_participants` | Хранит last_read_at для подсчёта непрочитанных. | 8 | — |
| `conversations` | — | 13 | — |
| `messages` | — | 12 | — |

```mermaid
erDiagram
    conversation_participants {
        uuid id PK "not null"
        uuid conversation_id FK "not null"
        uuid user_id "not null, -> auth.users"
        varchar(20) user_role "not null"
        timestamptz last_read_at "null"
        timestamptz last_delivered_at "null"
        boolean is_pinned "not null"
        timestamptz joined_at "not null"
    }
    conversations {
        uuid id PK "not null"
        varchar(30) kind "not null"
        uuid client_id "null, -> auth.users"
        uuid driver_id "null, -> auth.users"
        uuid order_id "null, -> orders.orders"
        varchar(30) group_code "null"
        varchar(255) title "null"
        varchar(255) avatar_path "null"
        uuid created_by_id "not null, -> auth.users"
        varchar(20) created_by_role "not null"
        boolean is_archived "not null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    messages {
        uuid id PK "not null"
        uuid conversation_id FK "not null"
        uuid sender_id "not null, -> auth.users"
        varchar(20) sender_role "not null"
        varchar(255) sender_name "not null"
        varchar(20) msg_type "not null"
        text text "not null"
        jsonb metadata "null"
        boolean is_archived "not null"
        timestamptz created_at "not null"
        uuid reply_to_id FK "null"
        boolean is_pinned "not null"
    }
    conversations ||--o{ conversation_participants : "conversation_id"
    conversations ||--o{ messages : "conversation_id"
    messages |o--o{ messages : "reply_to_id"
```

## baltoil_calls — `call_service`

Звонки (LiveKit). Таблиц: 2.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `call_participants` | — | 8 | — |
| `calls` | — | 9 | — |

```mermaid
erDiagram
    call_participants {
        uuid id PK "not null"
        uuid call_id FK "not null"
        uuid user_id "not null, -> auth.users"
        varchar(255) user_name "not null"
        varchar(20) user_role "not null"
        timestamptz invited_at "not null"
        timestamptz joined_at "null"
        timestamptz left_at "null"
    }
    calls {
        uuid id PK "not null"
        uuid conversation_id "not null, -> chat.conversations"
        varchar(64) room_name UK "not null"
        uuid initiated_by_id "not null, -> auth.users"
        varchar(255) initiated_by_name "not null"
        callstatus status "not null"
        timestamptz started_at "not null"
        timestamptz answered_at "null"
        timestamptz ended_at "null"
    }
    calls ||--o{ call_participants : "call_id"
```

## baltoil_notifications — `notification_service`

Уведомления, push-токены, email-настройки. Таблиц: 3.

| Таблица | Назначение | Колонок | Составные UNIQUE / индексы |
|---|---|---|---|
| `device_tokens` | Push-токен мобильного устройства (FCM registration token). | 6 | — |
| `email_prefs` | Персональные email-предпочтения (правки 2026-07-11). | 6 | — |
| `notifications` | — | 9 | — |

```mermaid
erDiagram
    device_tokens {
        uuid id PK "not null"
        uuid user_id "not null, -> auth.users"
        varchar(16) platform "not null"
        varchar(512) token UK "not null"
        timestamptz created_at "not null"
        timestamptz updated_at "not null"
    }
    email_prefs {
        uuid user_id PK "not null"
        boolean order_created "not null"
        boolean order_status "not null"
        boolean chat "not null"
        boolean calls "not null"
        boolean report "not null"
    }
    notifications {
        uuid id PK "not null"
        uuid user_id "not null, -> auth.users"
        notificationtype type "not null"
        varchar(255) title "not null"
        text body "not null"
        varchar(50) entity_type "null"
        uuid entity_id "null, -> полиморфная ссылка (тип в соседней колонке)"
        boolean is_read "not null"
        timestamptz created_at "not null"
    }
```

## Логические связи между БД

UUID-колонки, которые указывают в чужую БД. Это и есть «швы» системы: любая выборка через них = HTTP-вызов в другой сервис или денормализованный снимок (`buyer_snapshot`, `seller_snapshot`).

| БД | Колонка | Ссылается на |
|---|---|---|
| baltoil (auth) | `audit_logs.entity_id` | полиморфная ссылка (тип в соседней колонке) |
| baltoil (auth) | `client_profiles.tariff_id` | orders.tariffs |
| baltoil (auth) | `organization_files.uploaded_by_id` | auth.users |
| baltoil (auth) | `organizations.tariff_id` | orders.tariffs |
| baltoil (auth) | `refresh_tokens.rotated_to_id` | auth.refresh_tokens |
| baltoil_orders | `client_objects.client_id` | auth.users |
| baltoil_orders | `client_objects.organization_id` | auth.organizations |
| baltoil_orders | `client_objects.created_by_id` | auth.users |
| baltoil_orders | `contracts.client_id` | auth.users |
| baltoil_orders | `contracts.organization_id` | auth.organizations |
| baltoil_orders | `contracts.created_by_id` | auth.users |
| baltoil_orders | `documents.created_by_id` | auth.users |
| baltoil_orders | `idempotency_keys.order_id` | orders.orders |
| baltoil_orders | `idempotency_keys.payment_id` | orders.payments |
| baltoil_orders | `legal_entities.created_by_id` | auth.users |
| baltoil_orders | `order_audit_logs.actor_id` | auth.users |
| baltoil_orders | `order_status_logs.changed_by_id` | auth.users |
| baltoil_orders | `orders.client_id` | auth.users |
| baltoil_orders | `orders.organization_id` | auth.organizations |
| baltoil_orders | `orders.manager_id` | auth.users |
| baltoil_orders | `orders.driver_id` | auth.users |
| baltoil_orders | `orders.delivery_zone_id` | delivery.delivery_zones |
| baltoil_orders | `payments.client_id` | auth.users |
| baltoil_orders | `payments.created_by_id` | auth.users |
| baltoil_orders | `tariff_price_history.changed_by_id` | auth.users |
| baltoil_orders | `tariffs.created_by_id` | auth.users |
| baltoil_orders | `transport_bases.created_by_id` | auth.users |
| baltoil_orders | `transport_client_objects.client_id` | auth.users |
| baltoil_orders | `transport_client_objects.created_by_id` | auth.users |
| baltoil_orders | `transport_details.client_object_id` | orders.transport_client_objects |
| baltoil_orders | `transport_details.route_from_id` | orders.transport_bases / transport_client_addresses |
| baltoil_orders | `transport_details.route_to_id` | orders.transport_bases / transport_client_addresses |
| baltoil_delivery | `fuel_transactions.trip_id` | delivery.trips |
| baltoil_delivery | `fuel_transactions.order_id` | orders.orders |
| baltoil_delivery | `fuel_transactions.client_id` | auth.users |
| baltoil_delivery | `fuel_transactions.driver_id` | auth.users |
| baltoil_delivery | `fuel_transactions.created_by_id` | auth.users |
| baltoil_delivery | `tank_transactions.order_id` | orders.orders |
| baltoil_delivery | `tank_transactions.peer_tank_id` | delivery.fuel_tanks |
| baltoil_delivery | `tank_transactions.actor_id` | auth.users |
| baltoil_delivery | `trips.order_id` | orders.orders |
| baltoil_delivery | `trips.driver_id` | auth.users |
| baltoil_delivery | `trips.inv_client_id` | auth.users |
| baltoil_delivery | `vehicles.assigned_driver_id` | auth.users |
| baltoil_chat | `conversation_participants.user_id` | auth.users |
| baltoil_chat | `conversations.client_id` | auth.users |
| baltoil_chat | `conversations.driver_id` | auth.users |
| baltoil_chat | `conversations.order_id` | orders.orders |
| baltoil_chat | `conversations.created_by_id` | auth.users |
| baltoil_chat | `messages.sender_id` | auth.users |
| baltoil_calls | `call_participants.user_id` | auth.users |
| baltoil_calls | `calls.conversation_id` | chat.conversations |
| baltoil_calls | `calls.initiated_by_id` | auth.users |
| baltoil_notifications | `device_tokens.user_id` | auth.users |
| baltoil_notifications | `notifications.user_id` | auth.users |
| baltoil_notifications | `notifications.entity_id` | полиморфная ссылка (тип в соседней колонке) |
