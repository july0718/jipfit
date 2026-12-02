# 모델 작업 환경 (jipfit-model-lab 번들)

모델 실험(W3 승격 직전까지, W5·W6·W8)을 이 PC 밖에서 하려는 사람을 위한 안내입니다. 필요한 것은 저장소(`backend` 브랜치와 `lab` 이미지)와, 저장소 밖에 있는 `jipfit-model-lab` 폴더입니다. 이 폴더는 Git에도, DB 백업에도 없어서 이 번들(zip)로 따로 전달합니다.

## 받는 순서

**① 저장소를 받습니다.** `backend` 브랜치를 받습니다(`model` 브랜치는 `main`을 합쳐 만듭니다).

```powershell
git clone https://github.com/july0718/jipfit.git
cd jipfit
git switch backend
```

Docker Compose는 저장소 루트의 `.env`를 읽습니다. 팀 공유 폴더의 `.env`를 루트에 두세요(이미 있으면 그대로 씁니다).

**② zip을 저장소 옆에 풉니다.** 저장소 **옆** `..\jipfit-model-lab`에 둡니다. 폴더 이름이 이것이어야 `lab` 서비스가 자동으로 찾습니다.

```text
(저장소 상위 폴더)\
├─ jipfit\                  ← 저장소 (backend 브랜치)
│   ├─ backend\
│   ├─ operations\
│   └─ compose.yaml
└─ jipfit-model-lab\        ← zip을 푼 폴더
    ├─ panel-2026-11\       패널 (manifest.json 포함)
    ├─ extras\              구 단위 추가 피처 (심리 지표, 국면 나이)
    ├─ experiments\         ledger.csv, specs\, *.py
    ├─ reports\             지금까지의 실험 보고서 전부
    └─ candidates\
        └─ W2_hl48\         학습된 후보 (W3 승격 후보, W8 앙상블 구성원)
```

```powershell
Expand-Archive .\jipfit-model-lab-YYYYMMDD.zip -DestinationPath <저장소 상위 폴더>\jipfit-model-lab
```

`YYYYMMDD`는 받은 파일 이름의 날짜입니다.

**③ SHA-256을 확인합니다.** 풀기 전에, 같이 받은 `.sha256` 파일의 값과 아래 결과가 같아야 합니다.

```powershell
(Get-FileHash .\jipfit-model-lab-YYYYMMDD.zip -Algorithm SHA256).Hash.ToLower()
```

```powershell
Get-Content .\jipfit-model-lab-YYYYMMDD.sha256
```

**④ `lab` 이미지를 빌드합니다.** 저장소 루트에서 처음 한 번 합니다(LightGBM·CatBoost·XGBoost가 든 실험 전용 이미지라 몇 분 걸립니다).

```powershell
docker compose --profile lab build lab
```

**⑤ 동작을 확인합니다.** 아래가 표를 출력하면 번들이 정상입니다. `W2_hl48` 행이 보여야 합니다.

```powershell
docker compose run --rm lab python -m model_lab.summarize --lab /audit W2_hl48 W8_lgbm
```

**⑥ 이후 명령은 `operations/model-promotion.md` §8(실험 실행)과 §9(알고리즘 비교)를 따릅니다.** `lab` 서비스는 `..\jipfit-model-lab`을 `/audit`에 자동으로 붙이므로 `-v`가 필요 없습니다.

## 요구 사양

- Docker Desktop 메모리 **15.5GB 이상** 권장. `compare` 1회가 약 5GB를 쓰므로 동시에 **2개까지** 돌립니다.
- LSTM 실험만 NVIDIA GPU가 있는 PC에서 `backend\.venv-gpu`가 필요합니다(`operations/model-promotion.md` §9). 나머지는 CPU로 됩니다.

## 알려 둘 것

- **DB는 필요 없습니다.** 승격 직전까지의 실험 도구는 패널 폴더와 CSV만 읽습니다. 운영 DB에 접속하지 마세요.
- **승격은 백엔드 담당이 합니다.** `promote_model` 실행과 그 뒤(이미지 재빌드, 골든 케이스, 공개 기준 JSON, `main` 병합)는 모델 담당이 하지 않습니다.
- **패널은 12-03 중복 단지 병합 전 상태입니다.** `panel-2026-11`에는 중복 단지 4쌍이 아직 따로 들어 있습니다. 다시 내보내는 데 3.5~4.5시간이 걸려서 지금은 하지 않고, W3 승격 때 서비스 기준월로 다시 냅니다.
- **후보 산출물은 `W2_hl48`만 들어 있습니다.** 다른 후보(`W8_*` 등)의 보고서는 `reports\`에 있어 `summarize`로 볼 수 있지만, 그 모델 파일이 필요하면 백엔드 담당에게 전체 후보 번들(`-AllCandidates`)을 요청합니다.
- **실험 기록은 `experiments\ledger.csv`에 누적됩니다.** 같은 이름을 다른 설정으로 다시 쓰면 도구가 거부합니다.
