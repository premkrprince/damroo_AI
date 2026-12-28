WITH first_metformin AS (
    SELECT
        patient_id,
        MIN(start_date) AS first_metformin_date
    FROM medications
    WHERE drug_name = COALESCE(:drug, 'metformin')
    GROUP BY patient_id
),
adult_metformin AS (
    SELECT
        m.patient_id,
        m.first_metformin_date
    FROM first_metformin AS m
    JOIN patients AS p
        ON p.patient_id = m.patient_id
    -- Edit 18 here to change the default minimum age.
    WHERE m.first_metformin_date >= date(p.birth_date, printf('+%d years', COALESCE(:age, 18)))
),
qualifying_labs AS (
    SELECT a.patient_id
    FROM adult_metformin AS a
    JOIN observations AS o
        ON a.patient_id = o.patient_id
    WHERE o.lab_code = COALESCE(:lab, '4548-4')
      AND o.unit = :unit
      AND o.lab_date > a.first_metformin_date
      -- Edit 5.7 here to change the default HbA1c floor.
      AND o.lab_value > COALESCE(:threshold, 5.7)
      AND (:days IS NULL OR o.lab_date <= date(a.first_metformin_date, printf('+%d days', :days)))
      AND EXISTS (
          SELECT 1
          FROM conditions AS c
          WHERE c.patient_id = a.patient_id
            AND c.diagnosis_code = COALESCE(:diagnosis, '44054006')
      )
)
SELECT COUNT(DISTINCT patient_id) AS patient_count
FROM qualifying_labs;
