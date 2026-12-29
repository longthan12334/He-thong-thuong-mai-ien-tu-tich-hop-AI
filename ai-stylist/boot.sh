#!/usr/bin/env sh
set -eu

REPO_URL="${REPO_URL:-https://github.com/ducmanh-jr/AI_styles.git}"
BRANCH="${BRANCH:-main}"
TARGET_DIR="${TARGET_DIR:-/kaggle/working/AI_styles}"
MODE="${1:-distill}"
TARGET_SAMPLES="${TARGET_SAMPLES:-1500}"
WORKERS="${WORKERS:-8}"
OUT_DIR="${OUT_DIR:-/kaggle/working/aethelgard_stylist_v1}"

echo "=== [Aethelgard AI_styles Boot] repo=$REPO_URL branch=$BRANCH mode=$MODE ==="

if [ ! -d "$TARGET_DIR/.git" ]; then
    rm -rf "$TARGET_DIR"
    git clone -q --depth 1 --single-branch --branch "$BRANCH" "$REPO_URL" "$TARGET_DIR"
else
    git -C "$TARGET_DIR" remote set-url origin "$REPO_URL"
    git -C "$TARGET_DIR" fetch -q --depth 1 origin "$BRANCH"
    git -C "$TARGET_DIR" checkout -B "$BRANCH" "origin/$BRANCH"
    git -C "$TARGET_DIR" reset --hard -q "origin/$BRANCH"
fi

cd "$TARGET_DIR"
export FASHION_MALL_DB_PATH="$TARGET_DIR/data/fashion_mall.db"

if [ ! -f "/tmp/.ai_styles_deps_ok" ]; then
    echo ">>> Installing dependencies..."
    pip install -q --upgrade pip
    pip install -q -r "$TARGET_DIR/requirements.txt"
    if ! command -v cloudflared >/dev/null 2>&1; then
        curl -sL https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared
        chmod +x /usr/local/bin/cloudflared
    fi
    touch /tmp/.ai_styles_deps_ok
fi

case "$MODE" in
    bge|index)
        python "$TARGET_DIR/data_engine/enrich_catalog.py"
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" build-bge
        python "$TARGET_DIR/eval/eval_hard_retrieval.py"
        ;;
    distill)
        python "$TARGET_DIR/data_engine/enrich_catalog.py"
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" build-bge
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" distill --target "$TARGET_SAMPLES" --workers "$WORKERS"
        ;;
    sft)
        set -- train --stage sft --out "$OUT_DIR"
        if [ -n "${SFT_FILE:-}" ]; then set -- "$@" --sft "$SFT_FILE"; fi
        if [ -n "${DPO_FILE:-}" ]; then set -- "$@" --dpo "$DPO_FILE"; fi
        if [ -n "${RESUME_ADAPTER:-}" ]; then set -- "$@" --resume "$RESUME_ADAPTER"; fi
        if [ -n "${SFT_EPOCHS:-}" ]; then set -- "$@" --sft-epochs "$SFT_EPOCHS"; fi
        if [ -n "${DPO_EPOCHS:-}" ]; then set -- "$@" --dpo-epochs "$DPO_EPOCHS"; fi
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" "$@"
        ;;
    dpo)
        set -- train --stage dpo --resume "${RESUME_ADAPTER:-$OUT_DIR/stage1_sft_lora}" --out "$OUT_DIR"
        if [ -n "${SFT_FILE:-}" ]; then set -- "$@" --sft "$SFT_FILE"; fi
        if [ -n "${DPO_FILE:-}" ]; then set -- "$@" --dpo "$DPO_FILE"; fi
        if [ -n "${DPO_EPOCHS:-}" ]; then set -- "$@" --dpo-epochs "$DPO_EPOCHS"; fi
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" "$@"
        ;;
    train)
        set -- train --stage both --out "$OUT_DIR"
        if [ -n "${SFT_FILE:-}" ]; then set -- "$@" --sft "$SFT_FILE"; fi
        if [ -n "${DPO_FILE:-}" ]; then set -- "$@" --dpo "$DPO_FILE"; fi
        if [ -n "${RESUME_ADAPTER:-}" ]; then set -- "$@" --resume "$RESUME_ADAPTER"; fi
        if [ -n "${SFT_EPOCHS:-}" ]; then set -- "$@" --sft-epochs "$SFT_EPOCHS"; fi
        if [ -n "${DPO_EPOCHS:-}" ]; then set -- "$@" --dpo-epochs "$DPO_EPOCHS"; fi
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" "$@"
        ;;
    backup)
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" backup --out "$OUT_DIR"
        ;;
    eval)
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" eval \
            --adapter "${ADAPTER_DIR:-$OUT_DIR/stage2_dpo_lora}" \
            --name "${EVAL_NAME:-round1_14b_dpo}" \
            --limit "${EVAL_LIMIT:-0}"
        ;;
    serve)
        python "$TARGET_DIR/serving/kaggle_master_pipeline.py" serve --adapter "${ADAPTER_DIR:-$OUT_DIR/stage2_dpo_lora}"
        ;;
    *)
        echo "Unknown mode: $MODE (use: bge | distill | sft | dpo | train | backup | eval | serve)"
        exit 1
        ;;
esac
