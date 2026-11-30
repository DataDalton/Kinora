-- Realistic rows for the migration check, written at mesh_review_backup through the old triggers.
-- mesh_records: near rows over the next 90 days, rows that already expired, far future member.add
-- rows, rows past the weekly horizon and rows of this instance's own key.
-- mesh_global_records: held rows of many weights and relays, own rows, expired rows and far rows.
UPDATE mesh_settings SET public_key = repeat('a', 64) WHERE id = 1;
INSERT INTO meshes (id, mesh_uid, name, owner_key) VALUES
    (9001, md5('pt1')::varchar(32), 'Partition mesh one', repeat('b', 64)),
    (9002, md5('pt2')::varchar(32), 'Partition mesh two', repeat('c', 64));

INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at, received_at)
SELECT 9001 + (i % 2), md5('near' || i) || md5('near2' || i), (ARRAY['have', 'release.bundle', 'dead', 'address'])[1 + i % 4],
       lpad(to_hex(i % 23), 64, 'd'), i, repeat(md5(i::text), 2 + i % 20), repeat('0', 128),
       (NOW() AT TIME ZONE 'UTC') - make_interval(hours => i % 48),
       (NOW() AT TIME ZONE 'UTC') + make_interval(mins => 30 + (i * 37) % (90 * 24 * 60)),
       (NOW() AT TIME ZONE 'UTC') - make_interval(secs => i)
FROM generate_series(1, 3000) i;

INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
SELECT 9001, md5('gone' || i) || md5('gone2' || i), 'have', lpad(to_hex(i % 23), 64, 'd'), i,
       repeat(md5(i::text), 3), repeat('0', 128), (NOW() AT TIME ZONE 'UTC') - INTERVAL '40 days',
       (NOW() AT TIME ZONE 'UTC') - make_interval(mins => 10 + (i * 53) % (30 * 24 * 60))
FROM generate_series(1, 400) i;

INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
SELECT 9001 + (i % 2), md5('far' || i) || md5('far2' || i), 'member.add', repeat('b', 64), i,
       repeat(md5(i::text), 4), repeat('0', 128), (NOW() AT TIME ZONE 'UTC') - make_interval(days => i),
       (NOW() AT TIME ZONE 'UTC') + make_interval(days => 3650 - i)
FROM generate_series(1, 200) i;

INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
SELECT 9002, md5('beyond' || i) || md5('beyond2' || i), 'future.kind', lpad(to_hex(i % 5), 64, 'e'), i,
       repeat(md5(i::text), 5), repeat('0', 128), (NOW() AT TIME ZONE 'UTC'),
       (NOW() AT TIME ZONE 'UTC') + make_interval(days => 120 + i)
FROM generate_series(1, 50) i;

INSERT INTO mesh_records (mesh_id, record_id, kind, author_key, seq, payload, signature, created_at, expires_at)
SELECT 9001, md5('own' || i) || md5('own2' || i), 'dead', repeat('a', 64), i,
       repeat(md5(i::text), 6), repeat('0', 128), (NOW() AT TIME ZONE 'UTC'),
       (NOW() AT TIME ZONE 'UTC') + make_interval(days => 1 + i % 7)
FROM generate_series(1, 60) i;

INSERT INTO mesh_global_records (record_id, item_key, kind, author_key, info_hash, payload, signature, size, own, weight,
                                 charged_key, created_at, expires_at, received_at, pushed_at)
SELECT md5('g' || i) || md5('g2' || i), md5('ik' || i) || md5('ik2' || i) || md5('ik3' || i) || md5('ik4' || i),
       (ARRAY['malware', 'dead', 'release.speed', 'release.hashed'])[1 + i % 4], lpad(to_hex(i % 41), 64, 'f'),
       md5('h' || i) || 'abcdef01', repeat(md5(i::text), 1 + i % 9), repeat('0', 128), 32 * (1 + i % 9),
       i % 9 = 0, (ARRAY[0.05, 0.3, 0.6, 1.0])[1 + i % 4], CASE WHEN i % 3 = 0 THEN lpad(to_hex(i % 7), 64, '9') END,
       (NOW() AT TIME ZONE 'UTC') - INTERVAL '1 day',
       CASE WHEN i % 10 = 0 THEN (NOW() AT TIME ZONE 'UTC') - make_interval(mins => 15 + (i * 7) % 20000)
            WHEN i % 97 = 0 THEN (NOW() AT TIME ZONE 'UTC') + make_interval(days => 200 + i % 50)
            ELSE (NOW() AT TIME ZONE 'UTC') + make_interval(mins => 30 + (i * 41) % (90 * 24 * 60)) END,
       (NOW() AT TIME ZONE 'UTC') - make_interval(secs => i), CASE WHEN i % 9 = 0 THEN NOW() END
FROM generate_series(1, 4000) i;

-- The usage counters as recountUsage builds them at this revision, from every row held for others.
DELETE FROM mesh_global_store_usage;
INSERT INTO mesh_global_store_usage (scope, name, bytes, records)
SELECT scope, name, SUM(size), COUNT(*) FROM (
    SELECT 'total' AS scope, '' AS name, size FROM mesh_global_records WHERE NOT own
    UNION ALL SELECT 'author', author_key, size FROM mesh_global_records WHERE NOT own
    UNION ALL SELECT 'relay', charged_key, size FROM mesh_global_records WHERE NOT own AND charged_key IS NOT NULL
    UNION ALL SELECT 'range', substr(item_key, 1, 4), size FROM mesh_global_records WHERE NOT own
    UNION ALL SELECT 'young', '', size FROM mesh_global_records WHERE NOT own AND weight < 0.5
    UNION ALL SELECT 'yrange', substr(item_key, 1, 4), size FROM mesh_global_records WHERE NOT own AND weight < 0.5
) held GROUP BY scope, name;
