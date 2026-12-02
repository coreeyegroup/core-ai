ALTER TABLE users ADD COLUMN is_service BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE users ADD CHECK (NOT is_service OR (role='EDITOR' AND password_hash='!'));

ALTER TABLE automation_connections ADD COLUMN owner_id UUID REFERENCES users(id);
ALTER TABLE automation_connections ADD COLUMN service_user_id UUID UNIQUE REFERENCES users(id);

CREATE VIEW automation_connection_identities AS
SELECT c.id, owner.id AS owner_id, owner.username AS owner,
       owner.enabled AND owner.role='ADMIN' AND NOT owner.is_service AS owner_active,
       coalesce(service.id,owner.id) AS actor_id, coalesce(service.role,owner.role) AS role,
       CASE WHEN c.service_user_id IS NOT NULL THEN (service.enabled AND service.is_service)
            ELSE (owner.enabled AND owner.role='ADMIN' AND NOT owner.is_service)
       END AS available
FROM automation_connections c
JOIN users owner ON owner.id=coalesce(c.owner_id,c.created_by)
LEFT JOIN users service ON service.id=c.service_user_id;

ALTER TABLE automation_webhook_deliveries ADD COLUMN replay_generation INTEGER NOT NULL DEFAULT 0;
CREATE TABLE automation_webhook_replays (
    run_id UUID NOT NULL REFERENCES automation_webhook_deliveries(run_id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    replay_generation INTEGER NOT NULL,
    PRIMARY KEY(run_id,request_id)
);
