#!/usr/bin/env bash
#
# run_upload_test.sh — 后台稳定运行 1688→Ozon 自动传品（run_real.py）
#
# 目的：规避「前台长进程被运行环境 SIGKILL (exit 137)」的问题。
#       用 nohup 把 run_real.py 放到后台，脚本只需轻量等待并提取结果。
#
# 用法：
#   ./run_upload_test.sh                          # 用默认商品 sample_single_sku.json
#   ./run_upload_test.sh data/input/xxx.json      # 指定商品 JSON（相对项目根）
#   PYTHON=/path/to/python3 ./run_upload_test.sh  # 覆盖解释器（需含 requests）
#
# 功能：
#   1) 自动进入项目目录
#   2) 自动校验/读取 credentials（config/.credentials.json）
#   3) 后台启动 run_real.py（nohup）
#   4) 日志保存到 logs/run_<时间戳>.log
#   5) 轮询等待任务结束（含超时上限）
#   6) 输出 task_id / product_id / 最终状态
#
set -u

# ---- 1. 自动进入项目目录（脚本所在目录即项目根） ----
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR" || { echo "[FATAL] 无法进入项目目录: $SCRIPT_DIR" >&2; exit 2; }
PROJECT_ROOT="$SCRIPT_DIR"

# ---- 2. 解释器 ----
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "[FATAL] 未找到 python3，请设置 PYTHON=/path/to/python3" >&2
    exit 2
fi
if ! "$PYTHON" -c "import requests" >/dev/null 2>&1; then
    echo "[FATAL] 当前 python3 缺少 requests 依赖: $($PYTHON --version 2>&1)" >&2
    exit 2
fi

# ---- 3. 自动读取/校验 credentials（只校验存在与是否有值，绝不打印内容） ----
CRED_FILE="$PROJECT_ROOT/config/.credentials.json"
if [ ! -f "$CRED_FILE" ]; then
    echo "[FATAL] 缺少凭据文件: $CRED_FILE（请先在 config/.credentials.json 填入 Client-Id/Api-Key）" >&2
    exit 2
fi
CLIENT_ID_CNT=$("$PYTHON" -c "import json,sys; d=json.load(open('$CRED_FILE')) or {}; print(1 if d.get('client_id') else 0)")
API_KEY_CNT=$("$PYTHON"  -c "import json,sys; d=json.load(open('$CRED_FILE')) or {}; print(1 if d.get('api_key') else 0)")
if [ "$CLIENT_ID_CNT" != "1" ] || [ "$API_KEY_CNT" != "1" ]; then
    echo "[FATAL] config/.credentials.json 缺少 client_id 或 api_key，无法真机上传" >&2
    exit 2
fi
echo "[OK] 凭据已加载（已隐去内容）"

# ---- 4. 商品 JSON 参数 ----
INPUT="${1:-data/input/sample_single_sku.json}"
if [ ! -f "$INPUT" ]; then
    echo "[FATAL] 商品文件不存在: $INPUT" >&2
    exit 2
fi

# ---- 5. 日志文件 ----
mkdir -p "$PROJECT_ROOT/logs"
TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$PROJECT_ROOT/logs/run_${TS}.log"
echo "[OK] 日志将写入: $LOG_FILE"

# ---- 6. 后台启动 run_real.py ----
echo "[OK] 后台启动 run_real.py ..."
nohup "$PYTHON" "$PROJECT_ROOT/run_real.py" "$INPUT" >"$LOG_FILE" 2>&1 &
PID=$!
echo "[OK] 进程 PID=$PID  (商品: $INPUT)"

# ---- 7. 等待任务完成（含超时上限，默认 600s） ----
TIMEOUT="${UPLOAD_TIMEOUT:-600}"
WAIT=0
STEP=2
while kill -0 "$PID" 2>/dev/null; do
    sleep "$STEP"
    WAIT=$((WAIT + STEP))
    if [ "$WAIT" -ge "$TIMEOUT" ]; then
        echo "[WARN] 等待超时(${TIMEOUT}s)，尝试结束进程 PID=$PID ..." >&2
        kill "$PID" 2>/dev/null
        sleep 1
        break
    fi
done

# ---- 8. 结果输出 ----
STATUS_LINE="$(grep -E '^最终状态[[:space:]]*:' "$LOG_FILE" | tail -n1)"
TASK_LINE="$(grep -E '^task_id[[:space:]]*:'  "$LOG_FILE" | tail -n1)"
PROD_LINE="$(grep -E '^product[[:space:]]*:'  "$LOG_FILE" | tail -n1)"
OFFER_LINE="$(grep -E '^offer_id[[:space:]]*:' "$LOG_FILE" | tail -n1)"

echo
echo "========== 上传结果 =========="
[ -n "$STATUS_LINE" ] && echo "$STATUS_LINE" || echo "最终状态 : (未能从日志解析)"
[ -n "$TASK_LINE" ]  && echo "$TASK_LINE"  || echo "task_id  : (未能从日志解析)"
[ -n "$OFFER_LINE" ] && echo "$OFFER_LINE" || echo "offer_id : (未能从日志解析)"
[ -n "$PROD_LINE" ]  && echo "$PROD_LINE"  || echo "product  : (未能从日志解析)"
echo "============================="
echo "完整日志: $LOG_FILE"
echo

# 137 提示：若确实因运行环境被 SIGKILL（日志无结果），先确认是不是又以前台方式跑
if [ -z "${STATUS_LINE:-}" ]; then
    echo "[提示] 日志中未解析到最终状态。请查看日志确认是否有异常；" >&2
    echo "       若再次遇到 exit 137，说明是被运行环境终止，请用后台任务方式执行本脚本。" >&2
    exit 1
fi

case "$STATUS_LINE" in
    *IMPORTED*|*PROCESSING*) exit 0 ;;
    *) exit 1 ;;
esac
