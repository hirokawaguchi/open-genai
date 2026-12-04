# ibisOffice ブラウザー版（AGPL-3.0-only）。配布物はこのリポジトリに置かない。
# タグのソースを SHA-256 で照合し、保存と、開いている文書へのツール呼び出しの差分を当ててからビルドする。
# 対応するソースはタグ v<版> と、このディレクトリの patches/・fonts/。
# https://github.com/ibisjp/ibis-office/blob/v0.8.10/docs/web-embedding-ja.md

FROM node:22-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl build-essential pkg-config python3 unzip patch git \
 && rm -rf /var/lib/apt/lists/*
ENV RUSTUP_HOME=/usr/local/rustup \
    CARGO_HOME=/usr/local/cargo \
    PATH=/usr/local/cargo/bin:$PATH \
    CARGO_TERM_COLOR=never
RUN curl -fsSL https://sh.rustup.rs | sh -s -- -y --default-toolchain none --profile minimal \
 && rustup toolchain install nightly-2026-09-17 --profile minimal --target wasm32-unknown-unknown \
 && rustup default nightly-2026-09-17 \
 && cargo install wasm-bindgen-cli --version 0.2.128 --locked

ARG IBIS_OFFICE_VERSION=0.8.10
ARG IBIS_OFFICE_SOURCE_SHA256=33d7f53a7339ff9046ecedba40f2bb4bc09c87ba0020d97b027ecc209b9290bb
WORKDIR /src
COPY patches/keep-opened-source.patch /tmp/keep-opened-source.patch
RUN curl -fsSL -o source.tar.gz \
      "https://github.com/ibisjp/ibis-office/archive/refs/tags/v${IBIS_OFFICE_VERSION}.tar.gz" \
 && echo "${IBIS_OFFICE_SOURCE_SHA256}  source.tar.gz" | sha256sum -c - \
 && tar -xzf source.tar.gz \
 && cd "ibis-office-${IBIS_OFFICE_VERSION}" \
 && patch -p1 < /tmp/keep-opened-source.patch \
 && git config --global advice.detachedHead false \
 && checkout() { \
      name="$1"; sha="$2"; \
      rm -rf "forks/${name}"; \
      git init "forks/${name}"; \
      git -C "forks/${name}" remote add origin "https://github.com/ibisjp/${name}.git"; \
      git -C "forks/${name}" fetch --depth 1 origin "${sha}"; \
      git -C "forks/${name}" checkout FETCH_HEAD; \
    } \
 && checkout gpui-base 8b6275842651227e867c20169b6d6c0e7a11706e \
 && checkout gpui-component 2d97ffad87d21c5251125820357e0f2ba47ceb56 \
 && checkout gpui-pre 63dd0eeb74ddfa081612bd517f57263acb34ab3b \
 && checkout gpui-pre-apple 272edfce0b119f92e637d3d273625ac903dd0b0f \
 && checkout gpui-pre-linux ffc54da2af8f6c5520f8bfe7593f98f62cd3a382 \
 && checkout gpui-pre-macos 48e1e3450c4ab30821edbd89f72d79057ad92cf1 \
 && checkout gpui-pre-web 6dbc49fcaaf84324b9c78d3c0bb0ef26ec1c816c \
 && checkout gpui-pre-wgpu 2d25714673f78e9ea350a872bf2f10b53d07efdf \
 && checkout gpui-pre-windows 1dd0525b32cda98a099154d6f8ff6e2864310fc1 \
 && npm ci \
 && bash scripts/build-web.sh --release \
 && test -f www/index.html \
 && test -f www/main.js \
 && test -f www/license.md \
 && test -f www/pkg/ibis_office_app_bg.wasm

# フォント配信だけの変更で WASM を作り直さないよう、Web の一覧は後から組み込む。
WORKDIR /src/ibis-office-${IBIS_OFFICE_VERSION}
COPY patches/local-font-list.patch /tmp/local-font-list.patch
COPY fonts/font-list.ts www/open-genai-font-list.ts
COPY fonts/font-list.txt www/font-list.txt
RUN patch -p1 < /tmp/local-font-list.patch \
 && node_modules/.bin/tsc -p www \
 && mkdir -p www/fonts \
 && noto=https://raw.githubusercontent.com/notofonts/noto-cjk/f8d157532fbfaeda587e826d4cd5b21a49186f7c \
 && curl -fsSL --retry 3 "$noto/Sans/OTF/Korean/NotoSansCJKkr-Regular.otf" -o www/fonts/NotoSansCJKkr-Regular.otf \
 && curl -fsSL --retry 3 "$noto/Serif/OTF/Korean/NotoSerifCJKkr-Regular.otf" -o www/fonts/NotoSerifCJKkr-Regular.otf \
 && curl -fsSL --retry 3 "$noto/Sans/LICENSE" -o www/fonts/OFL.txt \
 && node -e 'const fs = require("node:fs"); for (const line of fs.readFileSync("www/font-list.txt", "utf8").split("\n")) { if (!line || line.startsWith("#")) continue; const {url, sha256} = JSON.parse(line); if (url.startsWith("fonts/")) console.log(`${sha256}  www/${url}`); }' > /tmp/office-fonts.sha256 \
 && echo '6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2  www/fonts/OFL.txt' >> /tmp/office-fonts.sha256 \
 && sha256sum -c /tmp/office-fonts.sha256

FROM nginx:1.30.7-alpine
ARG IBIS_OFFICE_VERSION=0.8.10
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/ibis-office-${IBIS_OFFICE_VERSION}/www /usr/share/nginx/html
# リクエストのたびに 74MB を圧縮しない。ブラウザが gzip を受けるときは .wasm.gz を返す。
RUN gzip -9 -c /usr/share/nginx/html/pkg/ibis_office_app_bg.wasm > /usr/share/nginx/html/pkg/ibis_office_app_bg.wasm.gz
COPY templates /usr/share/nginx/html/templates
COPY MODIFICATION.txt /usr/share/nginx/html/OPEN-GENAI-MODIFICATION.txt
EXPOSE 8080
