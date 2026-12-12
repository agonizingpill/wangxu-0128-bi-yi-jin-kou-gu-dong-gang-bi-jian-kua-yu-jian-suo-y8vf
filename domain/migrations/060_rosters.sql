-- 核读名录：鉴定回执批次 → 目录页 → 同班高低两条。
-- 设计原则：名录只保存回执引用与少量标量快照（回执号、初登分、笔尖型号、
-- 德/英译词），不复制整批回执载荷；512 对规模下首班两张的新增占用保持极小。

-- 批次内已送达的鉴定回执登记（来源仍是 appraisals 鉴定回执链，这里只做批次/页索引）。
CREATE TABLE IF NOT EXISTS roster_receipts (
    id INTEGER PRIMARY KEY,
    batch_no TEXT NOT NULL CHECK(length(batch_no) BETWEEN 1 AND 80),
    page_no INTEGER NOT NULL DEFAULT 1 CHECK(page_no BETWEEN 1 AND 100000),
    receipt_ref TEXT NOT NULL CHECK(length(receipt_ref) BETWEEN 1 AND 80),
    initial_score INTEGER NOT NULL CHECK(initial_score BETWEEN 0 AND 100),
    tier TEXT NOT NULL DEFAULT 'mid' CHECK(tier IN ('high','low','mid')),
    nib_ref TEXT NOT NULL DEFAULT '' CHECK(length(nib_ref) <= 80),
    nib_model TEXT NOT NULL DEFAULT '' CHECK(length(nib_model) <= 400),
    language TEXT NOT NULL DEFAULT '' CHECK(length(language) <= 12),
    term TEXT NOT NULL DEFAULT '' CHECK(length(term) <= 120),
    delivered INTEGER NOT NULL DEFAULT 1 CHECK(delivered IN (0,1)),
    source TEXT NOT NULL DEFAULT 'batch' CHECK(length(source) <= 80),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(batch_no, receipt_ref)
);
CREATE INDEX IF NOT EXISTS roster_receipts_page_model
    ON roster_receipts(batch_no, page_no, nib_model, initial_score);
CREATE INDEX IF NOT EXISTS roster_receipts_nib
    ON roster_receipts(batch_no, nib_ref);
CREATE INDEX IF NOT EXISTS roster_receipts_score
    ON roster_receipts(batch_no, initial_score);

-- 班次名录：每个班次一行，冻结同班的一张高档(82)与一张低档(38)回执；
-- 领取信息（质量员/幂等键/状态）也落在同一行，重试凭 (批次,班次) 或领取键回到原班。
CREATE TABLE IF NOT EXISTS roster_shifts (
    id INTEGER PRIMARY KEY,
    batch_no TEXT NOT NULL CHECK(length(batch_no) BETWEEN 1 AND 80),
    shift_no INTEGER NOT NULL CHECK(shift_no >= 1),
    page_no INTEGER NOT NULL CHECK(page_no >= 1),
    shift_in_page INTEGER NOT NULL CHECK(shift_in_page BETWEEN 1 AND 100000),
    nib_ref TEXT NOT NULL DEFAULT '' CHECK(length(nib_ref) <= 80),
    nib_model TEXT NOT NULL DEFAULT '' CHECK(length(nib_model) <= 400),
    high_receipt_ref TEXT NOT NULL CHECK(length(high_receipt_ref) BETWEEN 1 AND 80),
    low_receipt_ref TEXT NOT NULL CHECK(length(low_receipt_ref) BETWEEN 1 AND 80),
    high_score INTEGER NOT NULL CHECK(high_score BETWEEN 0 AND 100),
    low_score INTEGER NOT NULL CHECK(low_score BETWEEN 0 AND 100),
    inspector TEXT NOT NULL DEFAULT '' CHECK(length(inspector) <= 80),
    claim_key TEXT NOT NULL DEFAULT '' CHECK(length(claim_key) <= 96),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('planned','claimed','reading','completed')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    claimed_at TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(batch_no, shift_no),
    UNIQUE(batch_no, page_no, shift_in_page)
);
-- 同一批次内领取键唯一：断线重试携带原键时精确回到原班，不新增名录。
CREATE UNIQUE INDEX IF NOT EXISTS roster_shift_claim_key
    ON roster_shifts(batch_no, claim_key) WHERE claim_key <> '';
CREATE INDEX IF NOT EXISTS roster_shifts_batch_status
    ON roster_shifts(batch_no, status, shift_no);
CREATE INDEX IF NOT EXISTS roster_shifts_inspector
    ON roster_shifts(batch_no, inspector);

-- 班次内两张回执的投影（每班恰好 high/low 两行）。
-- UNIQUE(batch_no, receipt_ref) 保证每张回执在整批名录中只读一遍、不跨班重复。
CREATE TABLE IF NOT EXISTS roster_shift_receipts (
    id INTEGER PRIMARY KEY,
    shift_id INTEGER NOT NULL REFERENCES roster_shifts(id) ON DELETE CASCADE,
    batch_no TEXT NOT NULL CHECK(length(batch_no) BETWEEN 1 AND 80),
    shift_no INTEGER NOT NULL CHECK(shift_no >= 1),
    slot TEXT NOT NULL CHECK(slot IN ('high','low')),
    receipt_ref TEXT NOT NULL CHECK(length(receipt_ref) BETWEEN 1 AND 80),
    initial_score INTEGER NOT NULL CHECK(initial_score BETWEEN 0 AND 100),
    tier TEXT NOT NULL CHECK(tier IN ('high','low')),
    nib_ref TEXT NOT NULL DEFAULT '' CHECK(length(nib_ref) <= 80),
    nib_model TEXT NOT NULL DEFAULT '' CHECK(length(nib_model) <= 400),
    language TEXT NOT NULL DEFAULT '' CHECK(length(language) <= 12),
    term TEXT NOT NULL DEFAULT '' CHECK(length(term) <= 120),
    review_only INTEGER NOT NULL DEFAULT 0 CHECK(review_only IN (0,1)),
    candidate_eligible INTEGER NOT NULL DEFAULT 1 CHECK(candidate_eligible IN (0,1)),
    UNIQUE(shift_id, slot),
    UNIQUE(batch_no, receipt_ref)
);
CREATE INDEX IF NOT EXISTS roster_items_batch_shift
    ON roster_shift_receipts(batch_no, shift_no);

-- 按批次+班次读取核读结果的单语句投影。
CREATE VIEW IF NOT EXISTS roster_result_items AS
SELECT
    s.batch_no AS batch_no,
    s.shift_no AS shift_no,
    s.page_no AS page_no,
    s.shift_in_page AS shift_in_page,
    s.status AS shift_status,
    s.inspector AS inspector,
    s.claim_key AS claim_key,
    i.slot AS slot,
    i.receipt_ref AS receipt_ref,
    i.initial_score AS initial_score,
    i.tier AS tier,
    i.nib_ref AS nib_ref,
    i.nib_model AS nib_model,
    i.language AS language,
    i.term AS term,
    i.review_only AS review_only,
    i.candidate_eligible AS candidate_eligible
FROM roster_shifts s
JOIN roster_shift_receipts i ON i.shift_id = s.id;

-- 兼容视图/别名，方便按不同叫法直接查库。
CREATE VIEW IF NOT EXISTS review_roster_items AS
SELECT * FROM roster_result_items;
CREATE VIEW IF NOT EXISTS reading_roster_items AS
SELECT * FROM roster_result_items;
