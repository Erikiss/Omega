#!/usr/bin/env bash
# Prepare the disposable, CPU-only Colab VM. Run from any directory as root.
set -euo pipefail
umask 022

omega_dir=$(cd -- "$(dirname -- "$0")/.." && pwd)
petta_dir=$(cd -- "$omega_dir/../.." && pwd)
if [[ "$omega_dir" != "$petta_dir/repos/Omega" ]] ||
   [[ $(git -C "$petta_dir" rev-parse HEAD) != 7037f4c2ad378c52fc328004fe216d5118b674f0 ]]; then
    echo "Clone PeTTa v1.0.4 first, then clone Omega into its repos/Omega directory." >&2
    exit 1
fi
if (( EUID != 0 )); then
    echo "Run setup in a hosted Colab runtime (root is needed to install SWI-Prolog)." >&2
    exit 1
fi

unset PYTHONHOME PYTHONPATH VIRTUAL_ENV
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
apt-get -y install --no-install-recommends git build-essential libgomp1 poppler-utils

swi_ready() {
    swipl -q -g 'current_prolog_flag(version, V), V >= 100002, use_module(library(janus))' -t halt
}
if ! command -v swipl >/dev/null || ! swi_ready; then
    apt-get -y install --no-install-recommends software-properties-common
    add-apt-repository -y --no-update ppa:swi-prolog/stable
    apt-get -qq update
    apt-get -y install --no-install-recommends swi-prolog-nox
    swi_ready
fi

# Janus embeds the OS Python linked into SWI, which can differ from the
# Colab kernel's Python. The venv must use that same major/minor version.
python_version=$(swipl -q -g "use_module(library(janus)), py_call(platform:python_version_tuple(), T), T =.. [_, M, N, _], format('~w.~w', [M, N])" -t halt)
apt-get -y install --no-install-recommends "python${python_version}-venv" "python${python_version}-dev"
"/usr/bin/python${python_version}" -m venv "$petta_dir/.venv"
# shellcheck disable=SC1091
source "$petta_dir/.venv/bin/activate"

python3 -m pip install --upgrade pip
torch_requirement=$(grep -E '^torch==' "$omega_dir/requirements.txt")
python3 -m pip install --index-url https://download.pytorch.org/whl/cpu \
    --extra-index-url https://pypi.org/simple/ "${torch_requirement}+cpu"
bash "$omega_dir/scripts/install_dependencies.sh"

chroma_dir="$petta_dir/repos/petta_lib_chromadb"
chroma_ref=218484875d5d1bfb217a9a03d3983dc1ed9d406c
if [[ ! -e "$chroma_dir" ]]; then
    git clone https://github.com/patham9/petta_lib_chromadb.git "$chroma_dir"
fi
git -C "$chroma_dir" checkout --detach "$chroma_ref"

# Omega imports both src.* and top-level modules via PeTTa. Janus isolates
# its activated venv from PYTHONPATH, so add the checkout before its imports.
{
    echo '!(py-call (site.addsitedir "repos/Omega"))'
    cat "$omega_dir/run.metta"
} > "$petta_dir/run.metta"

export HF_HOME="$petta_dir/.cache/huggingface"
export SENTENCE_TRANSFORMERS_HOME="$petta_dir/.cache/sentence_transformers"
mkdir -p "$HF_HOME" "$SENTENCE_TRANSFORMERS_HOME"
env -u HF_HUB_OFFLINE -u TRANSFORMERS_OFFLINE python3 - <<'PY'
from sentence_transformers import SentenceTransformer

SentenceTransformer("intfloat/e5-large-v2", device="cpu")
PY
# Hugging Face may create private blobs even with umask 022. The agent
# loads these cached weights under its unprivileged OS account.
chmod -R a+rX "$SENTENCE_TRANSFORMERS_HOME"
