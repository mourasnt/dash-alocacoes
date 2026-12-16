CREATE TABLE IF NOT EXISTS poll_runs (
  id BIGSERIAL PRIMARY KEY,
  started_at TIMESTAMPTZ NOT NULL,
  finished_at TIMESTAMPTZ,
  status TEXT NOT NULL,
  weeks JSONB NOT NULL DEFAULT '[]'::jsonb,
  services_count INT NOT NULL DEFAULT 0,
  error TEXT
);

CREATE INDEX IF NOT EXISTS idx_poll_runs_started_at ON poll_runs (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_poll_runs_status ON poll_runs (status);

CREATE TABLE IF NOT EXISTS service_snapshots (
  id BIGSERIAL PRIMARY KEY,
  poll_id BIGINT NOT NULL REFERENCES poll_runs (id) ON DELETE CASCADE,
  polled_at TIMESTAMPTZ NOT NULL,
  service_date DATE NOT NULL,
  service_id BIGINT,
  travel_id TEXT NOT NULL,
  service_name TEXT NOT NULL DEFAULT '',
  carrier_name TEXT NOT NULL DEFAULT '',
  facility TEXT NOT NULL DEFAULT '',
  vehicle_type TEXT NOT NULL DEFAULT '',
  driver_allocated BOOLEAN NOT NULL DEFAULT FALSE,
  vehicle_allocated BOOLEAN NOT NULL DEFAULT FALSE,
  drivers JSONB NOT NULL DEFAULT '[]'::jsonb,
  vehicles JSONB NOT NULL DEFAULT '[]'::jsonb,
  status TEXT NOT NULL DEFAULT '',
  travel_status TEXT NOT NULL DEFAULT '',
  locked BOOLEAN NOT NULL DEFAULT FALSE,
  locked_driver BOOLEAN NOT NULL DEFAULT FALSE,
  locked_driver_reason TEXT NOT NULL DEFAULT '',
  locked_vehicle BOOLEAN NOT NULL DEFAULT FALSE,
  locked_vehicle_reason TEXT NOT NULL DEFAULT '',
  raw JSONB
);

CREATE INDEX IF NOT EXISTS idx_snapshots_date_service_polled
  ON service_snapshots (service_date, service_id, polled_at DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_travel_polled
  ON service_snapshots (travel_id, polled_at DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_polled
  ON service_snapshots (polled_at DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_poll_id
  ON service_snapshots (poll_id);
