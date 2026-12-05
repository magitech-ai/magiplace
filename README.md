<p align="center">
  <picture>
    <source
      media="(prefers-color-scheme: dark)"
      srcset="https://raw.githubusercontent.com/magitech-ai/.github/main/brand/collateral/readme-banner-dark.svg"
    />
    <source
      media="(prefers-color-scheme: light)"
      srcset="https://raw.githubusercontent.com/magitech-ai/.github/main/brand/collateral/readme-banner-light.svg"
    />
    <img
      alt="Magitech"
      src="https://raw.githubusercontent.com/magitech-ai/.github/main/brand/collateral/readme-banner-light.svg"
      width="100%"
    />
  </picture>
</p>

# magiplace

NiceGUI Web and Desktop hosts for Magimoire. Owns PARITY rows 120–127
under ADR 0025 decision 2. Depends on `magimoire` and the shared
`nicegui-ai` component layer; the harness never imports this package.

## Entry points

- `magi-web` — Web host (`--host`, `--port`, `--public-url`, `--trusted-host`,
  `--tls-cert`/`--tls-key`, `--no-open`).
- `magi-desktop` — Desktop host (`--host`, `--port`, `--window-size`,
  `--no-frameless`, `--no-update-check`).

Both hosts use one explicit, versioned host-facing contract
(`HostContract`): every call carries a `Principal`, unknown methods fail
closed, and the Desktop host additionally requires its in-memory owner
credential. The Plugins page is backed by the `magirunes` marketplace
with provider-kind components by default; dsh connectors are out of scope under D-046 (Composio is the connector strategy).
