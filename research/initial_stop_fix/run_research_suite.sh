#!/usr/bin/env bash
set -euo pipefail
PYTHON="${PYTHON:?PYTHON is required}"
export PYTHONIOENCODING=utf-8

run() {
  echo "===== RUN $* ====="
  "$PYTHON" "$@"
}

run atr_reset_test.py
for symbol in btc ethusdt solusdt; do
  RISK_FRAC=0.05 VOL_TARGET=0.25 run ema_pullback.py 24 20 8 "main_${symbol}" "${symbol}_1h.csv"
done
run ema_pullback.py 4 50 5 default_4h_btc btc_1h.csv
run ema_slope_trend.py 24 20 5 trend_control_btc btc_1h.csv
run slope_smooth_test.py
run timeframe_12h_2d.py
run scan_robustness.py
run vol_target_test.py
run walkforward.py
run dca_risk_scale_v1.py
run v1_portfolio_check.py
