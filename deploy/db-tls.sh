#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 2 || $1 != /* || $2 != /* ]]; then
    printf '%s\n' 'Usage: bash deploy/db-tls.sh /absolute/server-tls-dir /absolute/private-ca-dir' >&2
    exit 2
fi
mkdir -p -- "$1" "$2"
tls_dir=$(cd -- "$1" && pwd -P)
ca_dir=$(cd -- "$2" && pwd -P)
if [[ $tls_dir == / || $ca_dir == / || $tls_dir == "$ca_dir" ||
      $ca_dir/ == "$tls_dir/"* || $tls_dir/ == "$ca_dir/"* ]]; then
    printf '%s\n' 'Keep the private issuer and server files in separate directories.' >&2
    exit 2
fi
if [[ -n $(find "$tls_dir" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
    printf '%s\n' 'Choose an empty server output directory. Existing files were preserved.' >&2
    exit 2
fi
if [[ -L $ca_dir/ca.key || -L $ca_dir/ca.crt ]]; then
    printf '%s\n' 'Issuer files must not be symbolic links.' >&2
    exit 2
fi
if [[ ! -e $ca_dir/ca.key && ! -e $ca_dir/ca.crt ]]; then
    if [[ -n $(find "$ca_dir" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
        printf '%s\n' 'Choose an empty directory for a new issuer.' >&2
        exit 2
    fi
    chmod 700 -- "$ca_dir"
    openssl req -x509 -newkey rsa:3072 -noenc -sha256 -days 3650 \
        -subj '/CN=LinkedIn Publisher Database CA' \
        -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
        -addext 'keyUsage=critical,keyCertSign,cRLSign' \
        -keyout "$ca_dir/ca.key" -out "$ca_dir/ca.crt"
fi
[[ -f $ca_dir/ca.key && -f $ca_dir/ca.crt ]]
chmod 700 -- "$tls_dir" "$ca_dir"
chmod 600 -- "$ca_dir/ca.key"

scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/db.csr" "$scratch/extensions"; rmdir -- "$scratch"' EXIT
printf '%s\n' 'basicConstraints=critical,CA:FALSE' \
    'keyUsage=critical,digitalSignature,keyEncipherment' 'extendedKeyUsage=serverAuth' \
    'subjectAltName=DNS:db' > "$scratch/extensions"
openssl req -new -newkey rsa:3072 -noenc -sha256 -subj '/CN=db' \
    -keyout "$tls_dir/server.key" -out "$scratch/db.csr"
openssl x509 -req -sha256 -days 365 -in "$scratch/db.csr" \
    -CA "$ca_dir/ca.crt" -CAkey "$ca_dir/ca.key" \
    -set_serial "0x$(openssl rand -hex 16)" -extfile "$scratch/extensions" -out "$tls_dir/server.crt"
cp -- "$ca_dir/ca.crt" "$tls_dir/ca.crt"
chmod 644 -- "$tls_dir/ca.crt" "$tls_dir/server.crt"
chmod 600 -- "$tls_dir/server.key"
openssl verify -purpose sslserver -verify_hostname db -CAfile "$tls_dir/ca.crt" "$tls_dir/server.crt"
