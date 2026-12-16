# Sourced by build-linux.sh. Keeps a warm node_modules only while it matches package-lock.json.
#
# After each `npm ci` a stamp (lock sha256 + node and npm versions) is written inside node_modules.
# node_modules is reused only when the stamp matches exactly; changed, unknown or missing -> `npm ci`.

node_deps_stamp() {
  local dir="$1" sum pkg
  sum="$(sha256sum "$dir/package-lock.json" | cut -d' ' -f1)" || return 1
  pkg="$(sha256sum "$dir/package.json" | cut -d' ' -f1)" || return 1
  printf 'lock=%s\npackage=%s\nnode=%s\nnpm=%s\n' "$sum" "$pkg" "$(node --version)" "$(npm --version)"
}

ensure_node_modules() {
  local dir="$1" want
  want="$(node_deps_stamp "$dir")" || return 1
  if [[ -d "$dir/node_modules" && -f "$dir/node_modules/.echospeak-install-stamp" \
        && "$(cat "$dir/node_modules/.echospeak-install-stamp")" == "$want" ]]; then
    echo "node_modules in $dir match package-lock.json; reusing"
    return 0
  fi
  echo "node_modules in $dir are missing or stale; running npm ci"
  npm --prefix "$dir" ci || return 1
  # A dry run installs nothing, so it must not leave a stamp that vouches for node_modules.
  # `npm config get dry-run` covers env vars in any case, .npmrc and flags; if it fails, do not stamp.
  local dry
  dry="$(npm config get dry-run 2>/dev/null)" || return 0
  [[ "$dry" == "false" ]] || return 0
  printf '%s\n' "$want" > "$dir/node_modules/.echospeak-install-stamp"
}
