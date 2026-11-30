#!/usr/bin/env bash
set -euo pipefail

trivy_version="${TRIVY_VERSION:-0.76.2}"
case "$(uname -s):$(uname -m)" in
  Linux:x86_64) trivy_platform="Linux-64bit" ;;
  Linux:aarch64|Linux:arm64) trivy_platform="Linux-ARM64" ;;
  Darwin:x86_64) trivy_platform="macOS-64bit" ;;
  Darwin:arm64) trivy_platform="macOS-ARM64" ;;
  *)
    echo "Unsupported Trivy installation platform: $(uname -s) $(uname -m)" >&2
    exit 2
    ;;
esac

trivy_asset="trivy_${trivy_version}_${trivy_platform}.tar.gz"
trivy_base_url="https://github.com/aquasecurity/trivy/releases/download/v${trivy_version}"
trivy_tmp_dir="$(mktemp -d)"
trap 'rm -rf "$trivy_tmp_dir"' EXIT

curl --fail --location --retry 3 --output "${trivy_tmp_dir}/${trivy_asset}" "${trivy_base_url}/${trivy_asset}"
curl --fail --location --retry 3 --output "${trivy_tmp_dir}/checksums.txt" "${trivy_base_url}/trivy_${trivy_version}_checksums.txt"
(
  cd "$trivy_tmp_dir"
  trivy_checksum_line="$(awk -v asset="$trivy_asset" '$2 == asset { print; found = 1 } END { if (!found) exit 1 }' checksums.txt)"
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s\n' "$trivy_checksum_line" | sha256sum --check --status -
  elif command -v shasum >/dev/null 2>&1; then
    printf '%s\n' "$trivy_checksum_line" | shasum --algorithm 256 --check - >/dev/null
  else
    echo "sha256sum or shasum is required to verify the Trivy download." >&2
    exit 2
  fi
)

trivy_install_dir="${TRIVY_INSTALL_DIR:-${HOME}/.local/bin}"
mkdir -p "$trivy_install_dir"
tar -xzf "${trivy_tmp_dir}/${trivy_asset}" -C "$trivy_tmp_dir" trivy
install -m 0755 "${trivy_tmp_dir}/trivy" "${trivy_install_dir}/trivy"

if [[ -n "${GITHUB_PATH:-}" ]]; then
  printf '%s\n' "$trivy_install_dir" >> "$GITHUB_PATH"
fi
echo "Installed Trivy ${trivy_version} at ${trivy_install_dir}/trivy"
