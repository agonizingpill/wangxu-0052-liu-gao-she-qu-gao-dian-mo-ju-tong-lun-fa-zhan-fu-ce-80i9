-- Preserve every scored generation so a signed card keeps its original basis.
ALTER TABLE pressing_rounds ADD COLUMN revision integer NOT NULL DEFAULT 0;

ALTER TABLE band_posteriors DROP CONSTRAINT band_posteriors_pkey;
ALTER TABLE band_posteriors ADD COLUMN revision integer NOT NULL DEFAULT 0;
ALTER TABLE band_posteriors ADD COLUMN superseded_at timestamptz;
ALTER TABLE band_posteriors ADD PRIMARY KEY (round_code, revision, band);

-- A round can have more than one card over its life; only the newest one may be active.
ALTER TABLE insert_releases DROP CONSTRAINT insert_releases_pkey;
ALTER TABLE insert_releases ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY;
ALTER TABLE insert_releases ADD PRIMARY KEY (id);
ALTER TABLE insert_releases ADD COLUMN revision integer NOT NULL DEFAULT 0;
ALTER TABLE insert_releases ADD COLUMN basis_revision integer NOT NULL DEFAULT 0;
ALTER TABLE insert_releases ADD COLUMN active boolean NOT NULL DEFAULT true;
ALTER TABLE insert_releases ADD COLUMN deactivated_at timestamptz;
ALTER TABLE insert_releases ADD COLUMN deactivated_by text REFERENCES users(username);
ALTER TABLE insert_releases ADD COLUMN deactivation_reason text;
CREATE UNIQUE INDEX insert_releases_one_active ON insert_releases(round_code) WHERE active;
-- A deactivated card number may be signed again; only one copy may be live.
ALTER TABLE insert_releases DROP CONSTRAINT insert_releases_card_ref_key;
CREATE UNIQUE INDEX insert_releases_live_card ON insert_releases(card_ref) WHERE active;

CREATE TABLE piece_corrections (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    round_code text NOT NULL REFERENCES pressing_rounds(code),
    piece_ref text NOT NULL REFERENCES trial_pieces(ref),
    previous_stuck boolean NOT NULL,
    stuck boolean NOT NULL,
    note text,
    idempotency_key text UNIQUE,
    corrected_by text NOT NULL REFERENCES users(username),
    corrected_at timestamptz NOT NULL DEFAULT now(),
    revision integer NOT NULL,
    job_id bigint REFERENCES jobs(id) ON DELETE SET NULL,
    CHECK (previous_stuck <> stuck)
);
CREATE INDEX piece_corrections_round ON piece_corrections(round_code, id);
CREATE INDEX piece_corrections_piece ON piece_corrections(piece_ref, id);
