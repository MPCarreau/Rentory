-- Create the companies table.
CREATE TABLE IF NOT EXISTS companies (
    id BIGSERIAL PRIMARY KEY,
    name VARCHAR(150) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Create a default company for existing inventory.
INSERT INTO companies (name)
SELECT 'Rentory Demo Rentals'
WHERE NOT EXISTS (
    SELECT 1
    FROM companies
    WHERE name = 'Rentory Demo Rentals'
);

-- Extend users with account roles.
-- Existing users remain customers.
ALTER TABLE users
ADD COLUMN IF NOT EXISTS role VARCHAR(30)
NOT NULL DEFAULT 'customer'
CHECK (role IN ('customer', 'company_admin'));

-- Associate company administrators with their company.
ALTER TABLE users
ADD COLUMN IF NOT EXISTS company_id BIGINT
REFERENCES companies(id);

-- Associate inventory with its owning company.
ALTER TABLE items
ADD COLUMN IF NOT EXISTS company_id BIGINT
REFERENCES companies(id);

-- Assign existing inventory to the default company.
UPDATE items
SET company_id = (
    SELECT id
    FROM companies
    WHERE name = 'Rentory Demo Rentals'
    ORDER BY id
    LIMIT 1
)
WHERE company_id IS NULL;

-- Ensure every item belongs to a company.
ALTER TABLE items
ALTER COLUMN company_id SET NOT NULL;

-- Allow administrators to deactivate inventory
-- without deleting existing reservation records.
ALTER TABLE items
ADD COLUMN IF NOT EXISTS active BOOLEAN
NOT NULL DEFAULT TRUE;

-- Improve company inventory lookups.
CREATE INDEX IF NOT EXISTS idx_items_company_id
ON items(company_id);

-- Improve company administrator lookups.
CREATE INDEX IF NOT EXISTS idx_users_company_id
ON users(company_id);

-- Ensure administrators belong to a company.
-- and customers have no company affiliation.
-- This prevents invalid account configurations at the database level.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_users_role_company'
          AND conrelid = 'users'::regclass
    ) THEN
        ALTER TABLE users
        ADD CONSTRAINT chk_users_role_company
        CHECK (
            (role = 'customer' AND company_id IS NULL)
            OR
            (role = 'company_admin' AND company_id IS NOT NULL)
        );
    END IF;
END $$;