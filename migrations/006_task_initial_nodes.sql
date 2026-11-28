CREATE TABLE task_initial_nodes (
    task_id UUID NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    node_index INTEGER NOT NULL CHECK (node_index >= 0),
    node_id TEXT,
    node_type TEXT,
    node_data JSONB NOT NULL,
    position_x DOUBLE PRECISION,
    position_y DOUBLE PRECISION,
    PRIMARY KEY (task_id, node_index)
);

INSERT INTO task_initial_nodes (
    task_id,
    node_index,
    node_id,
    node_type,
    node_data,
    position_x,
    position_y
)
SELECT
    tasks.id,
    (nodes.node_ordinal - 1)::INTEGER,
    NULLIF(nodes.node_data ->> 'id', ''),
    NULLIF(nodes.node_data ->> 'type', ''),
    nodes.node_data,
    CASE
        WHEN jsonb_typeof(nodes.node_data -> 'x') = 'number'
        THEN (nodes.node_data ->> 'x')::DOUBLE PRECISION
    END,
    CASE
        WHEN jsonb_typeof(nodes.node_data -> 'y') = 'number'
        THEN (nodes.node_data ->> 'y')::DOUBLE PRECISION
    END
FROM tasks
CROSS JOIN LATERAL jsonb_array_elements(
    CASE
        WHEN jsonb_typeof(tasks.starter_graph -> 'nodes') = 'array'
        THEN tasks.starter_graph -> 'nodes'
        ELSE '[]'::JSONB
    END
) WITH ORDINALITY AS nodes(node_data, node_ordinal)
ON CONFLICT (task_id, node_index) DO NOTHING;