CREATE TABLE transmission_shifts (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE,
    quota bigint NOT NULL CHECK (quota BETWEEN 1 AND 1000000000),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE studio_rooms (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES transmission_shifts(id) ON DELETE CASCADE,
    label text NOT NULL,
    dataset_id uuid NOT NULL REFERENCES datasets(id),
    state text NOT NULL DEFAULT 'allocated'
        CHECK (state IN ('allocated', 'collected', 'revoked')),
    key_count integer NOT NULL CHECK (key_count BETWEEN 1 AND 5000),
    components integer NOT NULL CHECK (components BETWEEN 1 AND 5),
    cost bigint GENERATED ALWAYS AS (key_count * components) STORED,
    curve jsonb NOT NULL CHECK (jsonb_typeof(curve) = 'array'),
    allocation_token uuid NOT NULL,
    request_key text,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    collected_at timestamptz,
    revoked_at timestamptz,
    UNIQUE (shift_id, label),
    UNIQUE (created_by, request_key),
    CHECK ((state = 'collected') = (collected_at IS NOT NULL)),
    CHECK ((state = 'revoked') = (revoked_at IS NOT NULL))
);
CREATE INDEX studio_rooms_shift ON studio_rooms (shift_id, state, label);
CREATE INDEX transmission_shifts_recent ON transmission_shifts (created_at DESC, id DESC);
