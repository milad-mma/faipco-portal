-- PostgreSQL 16. Run on 167 and again on 168 before reopening writes.
-- Output contains only aggregate counts and hashes. No employee data is printed.
\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'UTC';
SET LOCAL DateStyle = 'ISO, YMD';
WITH legacy AS (
    SELECT 'registrations' AS category, id,
           to_jsonb(r) - ARRAY['contract_id','submitted_at','edited_at','coverage_start','withdrawn_at'] AS payload
    FROM insurance_registrations r WHERE COALESCE(to_jsonb(r)->>'contract_id','1')='1'
    UNION ALL
    SELECT 'members', m.id, to_jsonb(m)-'retired'
    FROM insurance_members m JOIN insurance_registrations r ON m.registration_id=r.id
    WHERE COALESCE(to_jsonb(r)->>'contract_id','1')='1'
    UNION ALL
    SELECT 'documents', d.id, jsonb_build_array(d.member_id,d.file_name,d.content_type,d.size_bytes,
                                               d.uploaded_at,encode(sha256(d.data),'hex'))
    FROM insurance_documents d JOIN insurance_members m ON m.id=d.member_id
    JOIN insurance_registrations r ON m.registration_id=r.id
    WHERE COALESCE(to_jsonb(r)->>'contract_id','1')='1'
    UNION ALL
    SELECT 'grants',g.id,to_jsonb(g)-ARRAY['contract_id','revoked_at']
    FROM insurance_registration_grants g WHERE COALESCE(to_jsonb(g)->>'contract_id','1')='1'
    UNION ALL
    SELECT 'sites',s.site_id,to_jsonb(s) FROM insurance_site_settings s
)
SELECT category, count(*) AS rows,
       encode(sha256(convert_to(string_agg(encode(sha256(convert_to(payload::text, 'UTF8')), 'hex'),'' ORDER BY id),'UTF8')),'hex') AS checksum
FROM legacy GROUP BY category ORDER BY category;
COMMIT;
