#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -ne 1 || ! -f $1/status ]]; then
    printf 'Usage: bash monitor.sh <batch-log-directory>\n' >&2
    exit 2
fi

job=$1
report=$job/samples/MATRIX.md
launcher=$job.launch.log
log=$job/monitor-2min.log
set -o noclobber
exec > "$log"
set +o noclobber

while :; do
    status=$(cat -- "$job/status")
    printf '[%s] %s\n' "$(date -Is)" "$status"
    if [[ -f $report ]]; then
        awk -F '|' '/^\| 20[0-9]+/ && $3 ~ /\// { printf "%s | 登录 %s | 两盘正常 %s | 中位数 %s\n", $2, $3, $4, $5 }
                       /^测试停止：/ { print }' "$report"
    fi
    if [[ -f $launcher ]]; then
        grep -E '核对包并更新一次|正常关机和上电采样|正常上电验证|NVMe 缺失|测试停止：|"TaskState"|"PercentComplete"' "$launcher" | tail -n 4 || true
    fi
    printf '\n'
    if [[ $status == 'finished '* ]]; then
        break
    fi
    if [[ $status =~ ^running\ ([0-9]+)$ && ! -d /proc/${BASH_REMATCH[1]} ]]; then
        printf '启动器进程已退出，未写入终态；请核对运行日志。\n'
        exit 1
    fi
    sleep 120
done
