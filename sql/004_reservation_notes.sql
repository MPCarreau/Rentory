-- Add optional rental notes without affecting existing reservations.

ALTER TABLE reservations
ADD COLUMN IF NOT EXISTS notes VARCHAR(500);