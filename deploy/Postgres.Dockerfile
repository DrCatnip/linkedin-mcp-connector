FROM postgres:17.12-trixie@sha256:97fb53376be3e4fb1a8a61421daa69dcc3bf2fa39bda3259f5245f9a455af1a9

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade \
        libc6=2.41-12+deb13u6 libc-bin=2.41-12+deb13u6 \
        libc-l10n=2.41-12+deb13u6 locales=2.41-12+deb13u6 \
        libssl3t64=3.5.10-1~deb13u1 openssl=3.5.10-1~deb13u1 \
        openssl-provider-legacy=3.5.10-1~deb13u1 \
    && rm -rf /var/lib/apt/lists/*
