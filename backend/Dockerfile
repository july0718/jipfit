FROM python:3.14.11-slim
WORKDIR /app
COPY requirements.txt requirements-lab.txt ./
ARG LAB=0
RUN if [ "$LAB" = "1" ]; then \
        apt-get update && apt-get install -y --no-install-recommends libgomp1 \
        && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -r requirements-lab.txt; \
    else pip install --no-cache-dir -r requirements.txt; fi
ENV OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
COPY indexed_reference.py backfill_history.py import_coordinates.py districts.py district_summary.py refresh.py automatic_metadata.py lifecycle_results.py lifecycle_inbox.py molit.py features.py fetch_macro.py macro_features.py ./
COPY apply_lifecycle_baseline.py delete_complexes.py lifecycle_admin.py facilities.py station_openings.py planned_stations.py rent_trades.py macro_series.py supply_release_dates.csv redevelopment.py building_ledger.py reb_stats.py ./
COPY forecast_tracking.py import_backtest.py performance_report.py price_metrics.py public_forecast.py ./
COPY sale_range24.py sale_range24.json M2_24_supply_rel-research-2026-12.joblib ./
COPY rental_api.py rentals.py rental_ingest.py rental_update.py ./
COPY db/rental_trades.sql db/zz_rental_activity.sql db/
COPY jeonse/__init__.py jeonse/activity.py jeonse/activity_api.py jeonse/activity_features.py \
    jeonse/dashboard.py jeonse/personal.py jeonse/personal_api.py jeonse/verify.py jeonse/
COPY jeonse/artifacts/jp6b4_manifest.json jeonse/artifacts/jp1_activity_model.joblib \
    jeonse/artifacts/model_manifest.json jeonse/artifacts/jp6b_spec.json \
    jeonse/artifacts/jp6b4_final_complex_map.csv jeonse/artifacts/jp6b4_area_allowlist.csv jeonse/artifacts/
RUN python -B -m jeonse.verify
COPY lifecycle_check/*.py lifecycle_check/
COPY data/school_reference.json data/future_info.json data/
COPY facilities_seed/ facilities_seed/
COPY db/user_accounts.sql db/trade_status.sql db/regions.sql db/metadata_refresh.sql db/trade_revisions.sql db/forecast_performance.sql db/long_horizon.sql db/
COPY accounts.py account_api.py account_mail.py database.py complex_list.py unit_types.py supply_areas.py main.py inference.py seoul_reference.py joint_model.py joint_model.joblib export_public_json.py check_public_json.py benchmark_web.py refresh_metadata.py ./
COPY seoul_audit_indexes.csv verify_southern.py evaluate_districts.py evaluate_seoul_holdout.py train_seoul.py seongdong_macro_audit.csv verify_service.py validate.py validate_api.py reference_prices.csv macro_raw.csv audit.csv.gz ./
COPY db/gwangjin/ db/gwangjin/
# model_explain_baseline.json (promote_model --explain-baseline) is optional: the pattern may match nothing.
COPY model_contract.py feature_registry.py sequence_inputs.py explain.py future_info.py nearby_places.py model_manifest.json model_explain_baseline.jso[n] ./
COPY models/*.py models/*.json models/
COPY feature_providers/*.py feature_providers/
COPY model_lab/ model_lab/
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
