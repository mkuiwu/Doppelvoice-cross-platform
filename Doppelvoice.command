#!/bin/zsh
set -eu
root=${0:A:h}
if [[ ! -x "$root/.venv/bin/python" ]]; then
    echo '请先按照 README.zh-CN.md 的 Mac 说明安装依赖。'
    exit 1
fi
export PYTHONPATH="$root/src"
exec "$root/.venv/bin/python" -P -m doppelvoice.mac
