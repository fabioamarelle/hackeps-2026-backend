CREATE TABLE IF NOT EXISTS class_admins (
    class_id UUID NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    teacher_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT class_admins_pkey PRIMARY KEY (class_id, teacher_id)
);

INSERT INTO class_admins (class_id, teacher_id)
SELECT id, teacher_id
FROM classes
ON CONFLICT (class_id, teacher_id) DO NOTHING;