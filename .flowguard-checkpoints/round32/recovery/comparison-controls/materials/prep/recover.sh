set -eu
source env.sh
export UV_CACHE_DIR="$WORK/venv-cache" UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
base="$WORK/audit/prep/exercises"
cd "$base"
mkdir -p v1-draft-summary.rbQxiZ v1-k1-handoff.VcdTsIzs/export
cp "$WORK"/proof/draft-comparison-receipts/v1-fixtures-provisional-summary.json v1-draft-summary.rbQxiZ/
cp "$WORK"/proof/comparison-preflight/visible-native-drafts.json v1-prep/visible-git-drafts.json
git -C "$WORK"/FlowGuard archive 52a61e7731d3c5a06b4280426178a64cd472fb7d flowguard pyproject.toml |tar -xf - -C v1-k1-handoff.VcdTsIzs/export
for folder in v1-channel.* v1-k1-hand* v1-k4-brid* v1-seeded.*;do mkdir -p "$folder/home" "$folder/tmp";done
if test ! -d venv;then
  uv venv --python "$WORK/venv/bin/python" venv
  uv pip install --python venv/bin/python pytest==9.2.0
fi
cd v1-seeded.rdcmFQbZ
for k in K1 K4 K2 K3-conflict K3-proposal K5 K6;do
  tmp=$(mktemp -d "$base/panel.XXXXXX")
  mkdir -p "$tmp"/{tmp,home}
  cp *.py run.sh "$tmp"/
  (cd "$tmp" && bash run.sh prepare "$k" >"$base/../draft-$k.json")
  echo "$k ${tmp##*/}"
done
