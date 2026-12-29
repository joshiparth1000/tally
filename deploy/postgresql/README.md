# Tally PostgreSQL

This local chart runs one PostgreSQL 17 primary using the digest-pinned Docker Official Image. It creates a StatefulSet, a headless service, a network policy and a retained dynamic claim. There is no automatic failover. Never scale beyond one replica or force-delete a pod on an unreachable node until the previous writer has been fenced. RWO on NFS does not guarantee fencing.

Load the reviewed profile on every eligible node from the repository root.

```sh
sudo install -m 0644 deploy/apparmor/tally-postgres /etc/apparmor.d/tally-postgres
sudo apparmor_parser -r -T /etc/apparmor.d/tally-postgres
```

Keep the private PID namespace, dropped capabilities, seccomp and non-root UID/GID 1000. The profile permits process signals inside this namespace. Check that the provisioner supports this ownership, mounts hard and uses durable server-side writes. Verify the CNI enforces network policies.

In namespace automation provision the tally-postgres-admin secret with a random password under password and the tally-postgres-tls TLS secret with a certificate covering tally-postgres and tally-postgres.automation.svc. Monitor certificate expiry and rotate before expiration, updating client trust and reloading PostgreSQL. Changing the admin secret alone cannot rotate an initialized database password.

```sh
helm lint deploy/postgresql
helm upgrade --install tally-postgres deploy/postgresql -n automation --wait
```

This creates infrastructure only. Use a separate restricted role for the application with sslmode=verify-full and the trusted certificate. Never expose the admin or TLS private key to Tally. Keep the old database until an offline migration, restore rehearsal and data comparison have passed. A retained claim is not a backup.

## Backend connection and recovery

The backend overlay reads url and ca from the tally-postgres-client Secret. The URL must use sslmode=verify-full and sslrootcert=/run/tally-db/ca.crt. The deployed database is tally. The tally_app role has a database-specific search_path of processor. Grant USAGE on that schema, SELECT and DML on its application tables, SELECT only on processor_identity and tally_schema, and USAGE and SELECT on sequences. Do not grant schema creation, role administration or access to staging copies.

Run the offline importer only with all SQLite writers stopped, a verified self-contained dry-run SQLite file and an empty dedicated target schema. Set TALLY_MIGRATION_URL privately for the migration owner with the target search_path. Run `python -m budget.pg_migrate /private/snapshot.sqlite` and repeat with `--verify` before starting any workers. Check that the application role resolves the same schema. Verify the source backup independently and keep its recovery key separate.

After the first PostgreSQL write, the SQLite copy is historical. Never simply restart the old deployment. Stop writers, capture a fresh PostgreSQL backup including sequences and role settings, reconcile all later decisions and external actions, then validate the restored database before starting one worker. Test restores in isolation.
