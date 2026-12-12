# Deploy on one Oracle Cloud Always Free VM

This runbook targets ₹0 per month for one small deployment. The estimate
assumes an eligible Always Free VM and boot volume in the tenancy's home
region, an eligible public IPv4 address, usage within Oracle's storage and
egress allowances, and the free Duck DNS subdomain. PostgreSQL, Gunicorn,
the publishing worker, and Caddy share the VM. Backups can be copied to
storage you already have. Check eligibility and the current cost estimate
before provisioning each resource. Billing alerts are soft limits.
[Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
· [OCI budgets](https://docs.oracle.com/en-us/iaas/Content/Billing/Concepts/budgetsoverview.htm)

For an approved Stage 7 rollout, follow [Remote MCP](REMOTE_MCP.md) after
the base deployment is healthy. Keep public MCP access disabled during
initial setup and verification.

For Stage 8, [Billing](BILLING.md) documents the new schema and plan limits.
The Oracle production Compose model keeps payment processing disabled.
Stage 9 startup and feature gates are documented in
[launch readiness](LAUNCH_READINESS.md) and [operations](OPERATIONS.md).
Keep public web access, registration, LinkedIn connection, search indexing
and public MCP networking closed until their respective gates are approved.
The [production handoff](LAUNCH_READINESS.md#production-handoff) lists the
ordered procedures and evidence required before inviting a pilot.

## 1. Create the account and VM manually

1. Sign up for Oracle Cloud Free Tier. Choose the home region carefully,
   enable MFA, and complete Oracle's identity and payment verification.
   Remain on the Free Tier. Provision only Always Free-eligible resources.
   [Oracle signup instructions](https://docs.oracle.com/en-us/iaas/Content/GSG/Tasks/signingup_topic-Sign_Up_for_Free_Oracle_Cloud_Promotion.htm)
2. From the OCI Console, open **Compute → Instances → Create instance** in
   the home region. Choose a supported Ubuntu LTS platform image and an
   eligible Ampere A1 Flex shape if capacity is available. Select ARM64
   Ubuntu for A1 and x86-64 Ubuntu for the AMD micro shape. The ARM option
   is preferable for running the database and an app on the same VM.
   Start with one small instance and size it within the allowances shown
   in the Console. The AMD micro shape has limited memory. Measure its
   startup and backup headroom before relying on it. If capacity is
   unavailable, wait or try another eligible availability domain in the
   home region.
   [Create an OCI instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)
   · [Always Free shape details](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
3. Choose an eligible boot volume and a public subnet with an internet
   gateway. Assign one public IPv4 address. Keep PostgreSQL files and
   TLS state on the VM's persistent Docker volumes. Check the Console
   estimate before adding storage, snapshots, or extra IPs.
   [OCI public IP addresses](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/managingpublicIPs.htm)
4. Configure stateful inbound rules for TCP 22 from your current admin IP
   (use a single-address CIDR), and TCP 80 and 443 from the internet.
   Review both subnet security lists and NSGs for broader rules. Keep
   5432, 8000, and Docker daemon ports closed. Permit outbound DNS, package
   downloads, ACME, and LinkedIn HTTPS as required. Leave IPv6 ingress and
   DNS AAAA disabled until you configure both explicitly.
   [OCI instance networking](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)
5. Set cost alerts and check billing regularly. Oracle documents that it
   may reclaim idle Always Free compute. Keep an encrypted backup off the
   VM and plan for downtime or unavailable replacement capacity.
   [Always Free capacity and idle reclamation](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)

From your laptop, generate an SSH key, upload the **public** key in the
instance wizard, and verify the server's SSH fingerprint before connecting.
`ubuntu` is the default SSH user on OCI Ubuntu images.
[Connect to an OCI Linux instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/connect-to-linux-instance.htm)

```powershell
ssh-keygen -t ed25519 -f "$HOME/.ssh/publisher_oci"
ssh -i "$HOME/.ssh/publisher_oci" ubuntu@YOUR_VM_PUBLIC_IPV4
```

## 2. Prepare the VM

Run these commands from the **Ubuntu VM over SSH**. Follow Docker's official
APT repository setup for Ubuntu, then install Docker Engine and the Compose
plugin. Use Compose v2.24.4 or newer. Keep Docker administration restricted
to trusted administrators. Anyone who can operate the Docker daemon can
control containers and access their mounted secrets.
[Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)

```sh
uname -m
# After enabling the official Docker APT repository:
sudo apt-get update
sudo apt-get install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo apt-get install git openssl age curl jq
sudo systemctl enable --now docker
sudo docker compose version
```

If using UFW, allow your SSH client before enabling the firewall and keep an
existing SSH session open while testing a new one. Allow 80 and 443 for HTTPS
and redirects. Preserve your existing firewall rules and keep the OCI ingress
rules above in place. Docker-published ports can bypass UFW's normal input
rules. The production stack publishes only the reverse proxy's two ports.
[Docker firewall guidance](https://docs.docker.com/engine/network/packet-filtering-firewalls/)

```sh
sudo ufw status verbose
# Replace ADMIN_IPV4 with your own current public address before applying.
sudo ufw allow from ADMIN_IPV4/32 to any port 22 proto tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
```

Clone the public repository over HTTPS and deploy a reviewed commit. If the
repository becomes private, prefer a dedicated read-only GitHub deploy key.
Verify the GitHub SSH host key before using it.
[GitHub deploy keys](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/managing-deploy-keys)

```sh
git clone https://github.com/DrCatnip/linkedin-mcp-connector.git
cd linkedin-mcp-connector
git switch --detach REVIEWED_COMMIT
```

## 3. Configure DNS, HTTPS, and OAuth manually

1. Create a free Duck DNS subdomain. Set its IPv4 address to the VM's public
   IP through the Duck DNS dashboard. If the IP changes, update DNS before
   expecting HTTPS or login to recover. Keep any DNS update token off GitHub
   and out of shell history. The provided Caddy configuration uses ordinary
   HTTP/TLS validation and does not need a DNS API token.
   [Duck DNS setup](https://www.duckdns.org/install.jsp)
2. Confirm the public DNS record resolves to the expected address and port
   80 and 443 reach the VM. Caddy issues and renews the public certificate,
   redirects HTTP to HTTPS, and persists certificate state. Keep
   `caddy_data` across updates. Set `PUBLIC_HOSTNAME` to the DNS hostname
   only, without an HTTPS prefix, path, or port.
   [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)
3. In the LinkedIn developer portal, verify the app has the publishing
   permission required for `w_member_social` and the sign-in scopes used
   by the app. Add the exact redirect URL
   `https://YOUR_NAME.duckdns.org/redirect` in the Auth settings. Transfer
   the client secret securely to the VM. A live OAuth or publishing smoke
   test requires separate approval.
   [LinkedIn authorization flow](https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow)
   · [LinkedIn API access](https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access)

Caddy is the only public proxy. Its fixed IP on the internal proxy network
is the exact address trusted by Gunicorn. Caddy ignores public clients'
forwarded values, sets the upstream HTTPS scheme, and removes competing
forwarding headers. Keep the proxy subnet disjoint from the OCI VCN and
other Docker networks. If changing it, set `PROXY_SUBNET`,
`PROXY_DYNAMIC_SUBNET`, and `PROXY_IPV4` together. Keep the dynamic range inside
the proxy subnet and keep Caddy's static address outside the dynamic range.
Access and error logs omit request and response headers and
request URIs. Callback access logging is skipped.
[Caddy reverse proxy header defaults](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

## 4. Prepare secrets and private PostgreSQL TLS

Create a private configuration directory outside the repository. The two
application URLs use `sslmode=verify-full` and a custom CA. The TLS
certificate identifies `db`, the Compose service name, in its DNS SAN.
PostgreSQL requires TLS and SCRAM on the private database network. Its admin
role is reachable for maintenance through a local Unix socket with peer
authentication. The app uses a separate DML-only role. Alembic uses the schema
owner. Neither role is a database superuser.
[PostgreSQL TLS verification](https://www.postgresql.org/docs/17/libpq-ssl.html)
· [PostgreSQL client authentication](https://www.postgresql.org/docs/17/auth-pg-hba-conf.html)

```sh
umask 077
install -d -m 700 "$HOME/publisher-secrets"
openssl rand -hex 32 > "$HOME/publisher-secrets/postgres-init-password"
install -m 600 deploy/production.env.example "$HOME/publisher-secrets/production.env"
# Prefer running issuance on a trusted offline machine with OpenSSL 3.
bash deploy/db-tls.sh "$HOME/publisher-secrets/postgres-tls" /absolute/private-ca-dir
```

If issuing offline, copy only `server.crt`, `server.key`, and `ca.crt`
to the VM's TLS directory. Keep `ca.key` encrypted and secured off the VM.
The database mounts the server files read-only and copies its key into a
private tmpfs. The app and migration container mount only `ca.crt`.
For renewal, issue with the same CA into a new directory, validate its
expiry and DNS name, stop the web and worker, and update `PG_TLS_DIR`.
Recreate PostgreSQL and bring the services back through readiness checks.
Do not change the Fernet key during a certificate rotation.

Edit the external environment file in a private editor. Generate distinct
database role passwords and insert URL-encoded forms into the two URLs
(random hex needs no additional escaping). Generate a random Flask secret
and valid Fernet key locally. Keep the role passwords available to enter at
the interactive prompts in the next step. Select a distinct image tag for
each app revision so rollback can reuse the previous image. Never print
the rendered Compose configuration with credentials.

Set `SETUP_CLIENT_CIDR` to your current public IPv4 address with `/32`.
Caddy denies HTTPS application access from other addresses during setup.
Test from the permitted connection and confirm a different connection
receives HTTP 403. If your address changes, update the CIDR and recreate
the Caddy service. Keep restricted access in place until public access
has been approved. HTTP redirects and certificate validation remain available.

```sh
openssl rand -hex 32
python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Store these outputs directly in your secret store or private editor. The
session key and Fernet key serve different purposes. Retain the Fernet key
securely off the VM because it decrypts LinkedIn tokens stored in PostgreSQL.

## 5. Deploy and verify

Obtain production image security clearance on the selected Oracle VM
architecture before deployment. See the [Stage 9.5 tracker](STAGE9_5_PROGRESS.md)
and [security clearance procedure](SECURITY.md#production-image-clearance).
Clearance, refreshed Always Free availability and approval to provision
are separate decisions.

The following examples use `sudo` for Docker. A trusted Docker
administrator can omit it if their account already has access. The wrapper
always requires an explicit environment file and uses the production Compose
file. Review the scripts before running them.

```sh
envfile="$HOME/publisher-secrets/production.env"
clearance="$HOME/publisher-secrets/image-clearance.json"
sudo bash deploy/ops.sh "$envfile" build
sudo bash deploy/ops.sh "$envfile" validate
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" clearance-check
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" db
sudo bash deploy/ops.sh "$envfile" bootstrap
sudo bash deploy/ops.sh "$envfile" passwords
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" migrate
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" start
sudo bash deploy/ops.sh "$envfile" verify YOUR_NAME.duckdns.org
```

`bootstrap` creates roles and grants on a fresh production volume.
The password command uses interactive PostgreSQL prompts. The migration
command runs Alembic once using the owner login, then grants runtime access.
Normal startup performs no migration. The health command checks Caddy's
public HTTPS route and the worker heartbeat. From your laptop, verify
`http://YOUR_NAME.duckdns.org/` redirects to HTTPS and that the certificate
is trusted. PostgreSQL and Gunicorn have no host ports.

Before opening signup broadly, review the authentication abuse controls in
the [production security guide](DEPLOYMENT.md#ci-and-deployment-handoff).
The stock Caddy configuration here does not add login rate limiting.

## 6. Update or roll back

Before maintenance, make and test an encrypted backup. Record the current
Git revision and image tag, and retain that image. Stop the edge proxy and
app processes with the old checkout. Keep the database running. Fetch the
approved revision, switch to it, and set new application and Caddy image
tags. Build and review the exact new images, update the owner-approved
clearance file, and bring the cleared database image up before migrating.
Then start and verify the stack.
Do not casually change the base PostgreSQL major version.

```sh
sudo bash deploy/ops.sh "$envfile" stop
git fetch origin
git switch --detach NEXT_REVIEWED_COMMIT
# Set PUBLISHER_IMAGE, PUBLISHER_CADDY_IMAGE and PUBLISHER_POSTGRES_IMAGE to new release tags.
sudo bash deploy/ops.sh "$envfile" build
# Refresh the owner-approved clearance file for the exact images.
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" db
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" migrate
sudo PUBLISHER_IMAGE_CLEARANCE_FILE="$clearance" bash deploy/ops.sh "$envfile" start
sudo bash deploy/ops.sh "$envfile" verify YOUR_NAME.duckdns.org
```

For application rollback, stop the app processes and return to the
previous checkout and image tag if that app supports the current schema.
If the schema has an incompatible change, keep services stopped and plan
a forward fix or restore to a **separate** PostgreSQL instance using the
matching application release. Switching back an image does not reverse
database migrations or posts that LinkedIn has already received.

## 7. Back up and rehearse restoration

Generate an age identity on a trusted machine and retain it in encrypted
off-VM storage. Give the VM only its public age recipient for scheduled
backups. Use a private directory outside the repository. The dump is
streamed directly into encryption, and a complete archive appears under
the final filename only after the full pipeline succeeds.
[age documentation](https://github.com/FiloSottile/age)
· [PostgreSQL backup and restore](https://www.postgresql.org/docs/17/backup-dump.html)

```sh
# Trusted machine. Keep the generated private identity secret.
age-keygen -o /private/location/publisher.agekey
age-keygen -y /private/location/publisher.agekey

# VM. Replace the example recipient with the public age1 value.
sudo bash deploy/ops.sh "$envfile" backup /var/backups/linkedin-publisher age1PUBLIC_RECIPIENT

# Verification host with the deployment tools and access to the age identity.
sudo bash deploy/ops.sh "$envfile" restore-test /absolute/encrypted.dump.age /private/location/publisher.agekey

# Optional retention. Review off-VM copies before pruning.
sudo bash deploy/ops.sh "$envfile" prune /var/backups/linkedin-publisher 14
```

`restore-test` verifies age authentication by consuming the stream and
performs a real restore into a fresh, network-disabled container. It checks
the restored schema and foreign key and prints the restored user count.
It accepts no target database argument and never touches the application DB.
For disaster recovery, restore the verified archive to a new dedicated
PostgreSQL instance with appropriate roles. Test readiness, permissions,
and historical data there. Keep workers stopped until you review jobs that
were in progress at the time of the snapshot and reconcile possible
publishes since then. Switch application traffic only after verification.

Schedule backups with cron or a systemd timer under an authorized operator.
Copy encrypted archives off the VM and rehearse recovery regularly. Keeping
only same-VM backups leaves you exposed to volume loss, instance reclamation,
and accidental deletion. Keep the Fernet key and age identity separately.

## Architecture and checks

The production stack uses one app image for web, worker, and migrations.
PostgreSQL and Caddy use official multi-architecture images. There are no
hard-coded CPU architecture overrides. CI defines isolated production smoke
jobs on native GitHub AMD64 and ARM64 Linux runners. Those jobs use synthetic
settings, a local HTTPS CA, and internal-only Docker networks. They check
proxy trust, database TLS, worker health, and encrypted backup restoration.
Runtime on an actual Oracle VM, public certificate issuance, and live OAuth
still require manual verification.
[GitHub-hosted runner architectures](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
