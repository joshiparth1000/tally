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
