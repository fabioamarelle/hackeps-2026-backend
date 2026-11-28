ALTER TABLE student_task_progress
    ADD COLUMN started_at TIMESTAMPTZ,
    ADD COLUMN teacher_grade NUMERIC(3, 1),
    ADD COLUMN teacher_feedback TEXT,
    ADD COLUMN graded_by UUID REFERENCES users(id) ON DELETE SET NULL,
    ADD COLUMN graded_at TIMESTAMPTZ,
    ADD CONSTRAINT ck_student_task_progress_teacher_grade_range
        CHECK (teacher_grade IS NULL OR teacher_grade BETWEEN 0 AND 10);