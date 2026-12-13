-- Hospital price vs Medicare star rating. Placeholders like ${general} are filled by pricetx.quality.
--
-- Unit of analysis is the hospital (CCN), not the tax ID:
--   * only tax IDs that map to exactly one hospital are used
--   * a hospital with several such tax IDs is represented by its main contract (most prices)
--   * that main contract must also be the hospital's largest contract overall, otherwise its real prices sit in
--     a system-wide contract and the hospital is left out
--   * location comes from the hospital's own ZIP code
--
-- The price index is rounded to 6 decimals so hospitals with identical contracts tie exactly, and the module runs
-- single-threaded so floating-point sums are added in a fixed order. Together they make repeated runs identical.

CREATE OR REPLACE TABLE dim_hospital_quality AS
SELECT lpad(trim("Facility ID"), 6, '0') AS ccn, "Facility Name" AS hospital_name, "City/Town" AS city,
       "State" AS state, lpad(left(trim("ZIP Code"), 5), 5, '0') AS zip5,
       "Hospital Type" AS hospital_type, "Hospital Ownership" AS ownership,
       TRY_CAST("Hospital overall rating" AS INTEGER) AS rating
FROM read_csv('${general}', header = true, all_varchar = true);

CREATE OR REPLACE TABLE bridge_npi_ccn AS
WITH enr AS (
  SELECT "ENROLLMENT ID" AS enrollment_id, TRY_CAST("NPI" AS BIGINT) AS npi, lpad(trim("CCN"), 6, '0') AS ccn
  FROM read_csv('${enrollments}', header = true, all_varchar = true)
  WHERE "CCN" IS NOT NULL
),
extra AS (
  SELECT "ENROLLMENT ID" AS enrollment_id, TRY_CAST("NPI" AS BIGINT) AS npi
  FROM read_csv('${additional}', header = true, all_varchar = true)
)
SELECT npi, ccn FROM enr WHERE npi IS NOT NULL
UNION
SELECT extra.npi, enr.ccn FROM extra JOIN enr USING (enrollment_id) WHERE extra.npi IS NOT NULL;

CREATE OR REPLACE TABLE bridge_tin_ccn AS
SELECT DISTINCT g.tin_value, m.ccn
FROM (SELECT DISTINCT tin_value, npi FROM group_providers) g
JOIN bridge_npi_ccn m USING (npi);

CREATE OR REPLACE TABLE business_quality AS
SELECT x.tin_value, count(*) AS ccns, count(q.rating) AS rated_ccns, avg(q.rating) AS rating
FROM bridge_tin_ccn x LEFT JOIN dim_hospital_quality q USING (ccn)
GROUP BY 1;

-- Price index: price / Texas hospital median per network and procedure, geometric mean across procedures
CREATE OR REPLACE TABLE hospital_price_index AS
WITH obs AS (
  SELECT f.network, f.billing_code, f.tin_value, f.rate
  FROM fact_business_price f
  JOIN dim_business b USING (tin_value)
  JOIN dim_procedure p USING (billing_code_type, billing_code)
  WHERE b.state = 'TX' AND b.facility_type = 'Hospital' AND f.billing_class = 'institutional'
    AND p.category IN ('imaging', 'lab', 'surgery', 'maternity', 'inpatient')
    AND f.setting = CASE WHEN p.billing_code_type = 'MS-DRG' THEN 'inpatient' ELSE 'outpatient' END
    AND p.billing_code <> '29826'
),
med AS (
  SELECT network, billing_code, median(rate) AS med
  FROM obs GROUP BY ALL HAVING count(*) >= ${min_hospitals}
)
SELECT o.tin_value, count(*) AS observations, count(DISTINCT o.billing_code) AS procedures,
       round(exp(avg(ln(o.rate / m.med))), 6) AS price_index
FROM obs o JOIN med m USING (network, billing_code)
GROUP BY 1 HAVING count(*) >= ${min_observations};

CREATE OR REPLACE TABLE hospital_value AS
WITH one_hospital_tins AS (
  SELECT tin_value, any_value(ccn) AS ccn FROM bridge_tin_ccn GROUP BY 1 HAVING count(*) = 1
),
largest_contract AS (  -- biggest contract touching each hospital, including system-wide tax IDs
  SELECT x.ccn, max(h.observations) AS max_observations
  FROM bridge_tin_ccn x JOIN hospital_price_index h USING (tin_value)
  GROUP BY 1
),
main_contract AS (
  SELECT t.ccn, h.tin_value, h.price_index, h.observations, h.procedures,
         count(*) OVER (PARTITION BY t.ccn) AS tins_for_hospital
  FROM hospital_price_index h JOIN one_hospital_tins t USING (tin_value)
  QUALIFY row_number() OVER (PARTITION BY t.ccn ORDER BY h.observations DESC, h.tin_value) = 1
)
SELECT c.ccn, c.tin_value, q.hospital_name,
       CASE WHEN z.zip5 IS NULL THEN 'Unknown' ELSE coalesce(z.cbsa_title, 'Non-metro') END AS metro,
       c.price_index, c.observations, c.procedures, c.tins_for_hospital, q.rating,
       (c.observations >= l.max_observations) AS is_largest_contract,
       (q.rating IS NOT NULL AND c.observations >= l.max_observations) AS single_rated_hospital
FROM main_contract c
JOIN largest_contract l USING (ccn)
JOIN dim_hospital_quality q USING (ccn)
LEFT JOIN '${zip_metro}' z ON z.zip5 = q.zip5
WHERE q.state = 'TX';