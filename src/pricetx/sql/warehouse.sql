-- Analysis warehouse. Placeholders like ${codes} are filled by pricetx.warehouse.
--
-- Comparison rules:
--   * only 'negotiated' dollar rates above zero with no billing-code modifier are compared
--   * one price per business (tax ID) per network, procedure, billing class and setting: its median rate
--   * a business is placed in the metro where most of its NPIs practise
--   * facility type and display name come from the business's organisation NPIs in the national registry;
--     'Hospital' means a general acute care hospital, other hospitals are 'Specialty hospital'
--
-- Every "pick the top one" below has an explicit tie-breaker so repeated runs give identical results.

CREATE OR REPLACE TABLE dim_procedure AS
SELECT code_type AS billing_code_type, code AS billing_code, category, label,
       CASE WHEN category IN ('visit', 'therapy') THEN 'professional' ELSE 'institutional' END AS compare_class
FROM read_csv('${codes}', header = true, all_varchar = true);

CREATE OR REPLACE TABLE dim_network AS
SELECT * FROM read_csv('${networks}', header = true, all_varchar = true);

CREATE OR REPLACE VIEW rates AS
SELECT * FROM read_parquet('${rates}', hive_partitioning = true);

CREATE OR REPLACE VIEW group_providers AS
SELECT * FROM read_parquet('${providers}', hive_partitioning = true);

CREATE OR REPLACE TABLE dim_business AS
WITH tin_npi AS (SELECT DISTINCT tin_value, npi FROM group_providers),
loc AS (
  SELECT t.tin_value, n.state,
         CASE WHEN n.npi IS NULL OR z.zip5 IS NULL THEN 'Unknown'
              ELSE coalesce(z.cbsa_title, 'Non-metro') END AS metro,
         count(*) AS k
  FROM tin_npi t
  LEFT JOIN '${nppes}' n USING (npi)
  LEFT JOIN '${zip_metro}' z ON z.zip5 = n.zip5
  GROUP BY ALL
),
best AS (  -- most common location; ties broken by metro, then state
  SELECT * FROM loc
  QUALIFY row_number() OVER (PARTITION BY tin_value ORDER BY k DESC, metro, state NULLS LAST) = 1
),
names AS (  -- most common name in the insurer file; ties broken alphabetically
  SELECT tin_value, business_name AS file_name
  FROM (SELECT tin_value, business_name, count(*) AS c FROM group_providers GROUP BY ALL)
  QUALIFY row_number() OVER (PARTITION BY tin_value ORDER BY c DESC, business_name NULLS LAST) = 1
),
sizes AS (SELECT tin_value, count(*) AS npis FROM tin_npi GROUP BY 1),
orgs AS (
  SELECT t.tin_value, n.name,
         CASE WHEN n.taxonomy LIKE '282N%' THEN 1                  -- general acute care hospital
              WHEN regexp_matches(n.taxonomy, '^28[2-6]') THEN 2   -- rehab, long-term care, psychiatric, other
              WHEN n.taxonomy = '261QA1903X' THEN 3                -- ambulatory surgery center
              WHEN n.taxonomy LIKE '261QR02%' THEN 4               -- imaging center
              WHEN n.taxonomy LIKE '291U%' THEN 5                  -- clinical lab
              WHEN n.taxonomy = '261QE0700X' THEN 6                -- freestanding ER
              ELSE 7 END AS rnk
  FROM tin_npi t JOIN '${nppes}' n USING (npi)
  WHERE n.entity_type = 2
),
ftype AS (  -- best facility rank per business and a registry name at that rank; ties broken alphabetically
  SELECT tin_value, rnk, name AS org_name
  FROM orgs
  QUALIFY row_number() OVER (PARTITION BY tin_value ORDER BY rnk, name NULLS LAST) = 1
)
SELECT names.tin_value,
       coalesce(ftype.org_name, names.file_name) AS business_name,
       names.file_name, best.metro, best.state, sizes.npis,
       CASE coalesce(ftype.rnk, 7) WHEN 1 THEN 'Hospital' WHEN 2 THEN 'Specialty hospital'
            WHEN 3 THEN 'Surgery center' WHEN 4 THEN 'Imaging center' WHEN 5 THEN 'Lab'
            WHEN 6 THEN 'Freestanding ER' ELSE 'Physician practice or other' END AS facility_type
FROM names JOIN sizes USING (tin_value) LEFT JOIN best USING (tin_value) LEFT JOIN ftype USING (tin_value);

CREATE OR REPLACE TABLE contract_mix AS
SELECT network, billing_code_type, billing_code, billing_class, negotiated_type,
       (billing_code_modifier IS NOT NULL) AS has_modifier, count(*) AS rate_rows
FROM rates GROUP BY ALL;

CREATE OR REPLACE TABLE fact_business_price AS
SELECT r.network, r.snapshot, r.billing_code_type, r.billing_code, r.billing_class, r.setting,
       g.tin_value, median(r.negotiated_rate) AS rate, count(*) AS rate_rows
FROM rates r
JOIN (SELECT DISTINCT network, provider_group_id, tin_value FROM group_providers) g
  USING (network, provider_group_id)
WHERE r.negotiated_type = 'negotiated' AND r.negotiated_rate > 0 AND r.billing_code_modifier IS NULL
GROUP BY ALL;

CREATE OR REPLACE TABLE agg_procedure_metro AS
SELECT f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting,
       coalesce(b.metro, 'All Texas') AS metro,
       count(*) AS businesses,
       quantile_cont(f.rate, 0.10) AS p10, quantile_cont(f.rate, 0.25) AS p25,
       median(f.rate) AS p50,
       quantile_cont(f.rate, 0.75) AS p75, quantile_cont(f.rate, 0.90) AS p90,
       quantile_cont(f.rate, 0.90) / nullif(quantile_cont(f.rate, 0.10), 0) AS spread
FROM fact_business_price f JOIN dim_business b USING (tin_value)
WHERE b.state = 'TX'
GROUP BY GROUPING SETS ((f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting, b.metro),
                        (f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting));

CREATE OR REPLACE TABLE agg_procedure_facility AS
SELECT f.network, f.billing_code_type, f.billing_code, f.billing_class, f.setting, b.facility_type,
       count(*) AS businesses, median(f.rate) AS p50
FROM fact_business_price f JOIN dim_business b USING (tin_value)
WHERE b.state = 'TX'
GROUP BY ALL;

-- Hospitals vs the setting that usually does the work outside a hospital
CREATE OR REPLACE TABLE agg_hospital_vs_alternative AS
WITH rule(category, alt, alt_class) AS (VALUES ('imaging', 'Imaging center', 'professional'),
                                               ('lab', 'Lab', 'institutional'),
                                               ('surgery', 'Surgery center', 'institutional'))
SELECT h.network, p.billing_code_type, p.billing_code AS code, p.label, p.category, rule.alt AS compared_with,
       h.businesses AS hospitals, h.p50 AS hospital_median,
       o.businesses AS others, o.p50 AS other_median, h.p50 / o.p50 AS ratio
FROM dim_procedure p JOIN rule USING (category)
JOIN agg_procedure_facility h ON h.billing_code_type = p.billing_code_type AND h.billing_code = p.billing_code
 AND h.facility_type = 'Hospital' AND h.billing_class = 'institutional' AND h.setting = 'outpatient'
JOIN agg_procedure_facility o ON o.network = h.network AND o.billing_code_type = h.billing_code_type
 AND o.billing_code = h.billing_code AND o.setting = h.setting
 AND o.facility_type = rule.alt AND o.billing_class = rule.alt_class
WHERE h.billing_code IS NOT NULL AND h.businesses >= ${min_compare} AND o.businesses >= ${min_compare}
  AND p.billing_code NOT IN ${add_on};