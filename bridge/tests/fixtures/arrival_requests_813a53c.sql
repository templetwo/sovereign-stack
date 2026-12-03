-- arrival_requests as written by sovereign-bridge 813a53c (before request_fingerprint and the
-- approved-row window). Made by the UNCHANGED arrival_gate.py through create_request/decide/poll;
-- created_at/decided_at then set by UPDATE to 2026-07-04 (the age of the 29 rows HQ closed).
-- Generator and log: studio:~/.sovereign/hq/lanes/runs/2026-11-11_door-and-signals-fix/bridge-builder/migration_fixture/
PRAGMA foreign_keys=OFF;
BEGIN TRANSACTION;
CREATE TABLE arrival_requests (
            rid             TEXT PRIMARY KEY,
            code            TEXT NOT NULL,
            source_instance TEXT,
            seat_description TEXT,
            requested_scope TEXT,
            granted_scope   TEXT,
            ttl_hours       INTEGER,
            status          TEXT NOT NULL,
            created_at      TEXT NOT NULL,
            decided_at      TEXT,
            decided_via     TEXT,
            requester_ip    TEXT,
            token_id        TEXT,
            last_poll_at    TEXT,
            poll_violations INTEGER NOT NULL DEFAULT 0,
            owner_pubkey    TEXT,
            key_id          TEXT
        );
INSERT INTO arrival_requests VALUES('arq_kl-Ko_w3fHi887Ae9Iw_K_mbE9403JVD','prairie-timber','fixture-pending','fixture: pending, never decided','["read"]','["read"]',1,'pending','2026-07-04T12:00:00.000000+00:00',NULL,NULL,'198.51.100.1',NULL,NULL,0,NULL,NULL);
INSERT INTO arrival_requests VALUES('arq_g_zDB8_zJ90KCGQ3nfS-qoR0yaCLfaC0','maple-umber','fixture-approved','fixture: approved, never polled','["read", "write"]','["read", "write"]',1,'approved','2026-07-04T12:00:00.000000+00:00','2026-07-04T12:01:00.000000+00:00','fixture','198.51.100.2',NULL,NULL,0,NULL,NULL);
INSERT INTO arrival_requests VALUES('arq__h3ciJ07gnupm5yJKcwYx7aXRnHkYM5n','granite-north','fixture-consumed','fixture: approved and polled once','["read"]','["read"]',1,'consumed','2026-07-04T12:00:00.000000+00:00','2026-07-04T12:01:00.000000+00:00','fixture','198.51.100.3','09f49b34c275',NULL,0,NULL,NULL);
COMMIT;
