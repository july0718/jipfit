# 운영 서버 백업과 복원

운영 서버를 다시 세우는 데 필요한 자료는 세 군데에 있습니다. `operations\backup.ps1`이 이것을 날짜별 폴더 하나에 묶습니다. 나머지(코드, 모델 파일, 표 정의, 시설 처음 자료)는 Git에서 받습니다.

| 자료 | 위치 | 백업 안 하면 |
| :--- | :--- | :--- |
| DB 전체 (단지·실거래·판정 결과·지문·계정 등) | Docker 볼륨 `jipfit_pg` | 서비스 전체를 잃음 |
| 멸실 판정 기준 자료·월별 캐시·판정 묶음 | `lifecycle-data/` | 다음 달 판정을 이어갈 수 없음 |
| 검증 메타데이터 수신함 | `verified-metadata/` | 대기 중인 묶음을 잃음 |
| 비밀번호·API 키·설정 | `.env` | 키를 다시 발급·설정해야 함 |

모델 작업 폴더(`jipfit-model-lab`)는 DB 백업에 들어 있지 않습니다. 번들 스크립트(`operations\pack_model_lab.ps1`)로 따로 묶습니다.

DB의 `complex_lifecycle_*` 표와 `lifecycle-data/reference/`는 함께 다음 달 판정의 기준이 됩니다. **복원할 때는 반드시 같은 백업 폴더의 덤프와 폴더를 함께 씁니다.**

## 백업

운영 PC에서 db 컨테이너가 떠 있을 때 실행합니다. DB와 원본 폴더는 바꾸지 않습니다. 저장소 루트(`compose.yaml`이 있는 폴더)에서 실행합니다.

```powershell
.\operations\backup.ps1
```

- 기본 저장 위치는 저장소 옆의 `jipfit-backups\jipfit-backup-<날짜-시각>\`입니다. 다른 곳에 두려면 `-Destination D:\jipfit-backups`처럼 지정합니다.
- 작업 중에는 폴더 이름 끝에 `.partial`이 붙고, 모든 단계가 성공해야 이름에서 빠집니다. `.partial`이 남은 폴더는 불완전하니 지우고 다시 실행합니다.
- 월간 멸실 판정이 도는 중이면 시작하지 않습니다(판정의 DB 잠금을 확인). 판정이 끝난 뒤 다시 실행합니다.
- 2026-11-28 기준 약 1분 30초, 650MB(덤프 25MB, `lifecycle-data` 609MB)입니다.
- 오래된 백업은 자동으로 지우지 않습니다. 필요 없는 폴더는 직접 지웁니다.
- 이 스크립트 이전에 저장소 루트에 만들었던 수동 덤프 4개는 `jipfit-backups\earlier-dumps\`로 옮겼습니다(설명은 그 폴더의 `README.md`). 덤프는 저장소 폴더 안에 두지 않습니다.

**언제 실행하나:** 월간 판정이 `applied`된 뒤(매달 1일 오전), api·updater를 다시 빌드하기 전, PC를 옮기거나 볼륨을 지우기 전.

**주의:** 백업 폴더에는 `.env`(API 키와 Named Tunnel 토큰)와 계정 정보가 든 전체 덤프가 있습니다. 이 PC나 개인 저장소에만 두고, Git이나 팀공유 폴더에 넣지 않습니다. 팀원에게 주는 덤프는 계정 데이터를 뺀 별도 덤프입니다.

### 백업 폴더 내용

| 파일 | 내용 |
| :--- | :--- |
| `jipfit.dump` | `pg_dump -Fc` 전체 덤프. 컨테이너 안에서 `pg_restore -l`로 읽히는지 확인한 뒤 꺼냄 |
| `lifecycle-data/` · `verified-metadata/` | 원본 폴더 복사본. 파일 수와 바이트 수가 원본과 같은지 확인함 |
| `.env` | 운영 `.env` 사본 |
| `MANIFEST.json` | 만든 시각, Git 커밋, 단지·실거래·지문 수, 마지막 월간 판정, 덤프 SHA-256 |

## 복원

같은 PC에서 볼륨을 잃었을 때와 새 PC로 옮길 때 모두 같습니다. `<백업>`은 백업 폴더 경로입니다.

**1. 코드 받기.** 새 PC라면 저장소를 받고, `MANIFEST.json`의 `git_commit` 또는 `main`을 씁니다.

```powershell
git clone https://github.com/july0718/jipfit.git
cd jipfit
```

**2. DB 밖 자료 되돌리기.** 기존 `lifecycle-data/`가 있으면 먼저 다른 이름으로 옮겨 둡니다.

```powershell
Copy-Item <백업>\.env .env
robocopy <백업>\lifecycle-data lifecycle-data /E
robocopy <백업>\verified-metadata verified-metadata /E
```

**3. DB 띄우기.** 복원 대상 PC에 기존 `tunnel-named`가 실행 중이면 먼저 `docker compose -f compose.yaml -f compose.named-tunnel.yaml stop tunnel-named`로 중지합니다. 다른 컨테이너는 아직 올리지 않습니다.

```powershell
docker compose --profile updates stop
docker compose up -d --wait db
```

**4. DB를 비우고 덤프 넣기.** 지금 DB의 내용은 모두 지워집니다.

```powershell
docker compose exec db dropdb -U jipfit --force jipfit
docker compose exec db createdb -U jipfit jipfit
docker compose cp <백업>\jipfit.dump db:/tmp/jipfit.dump
docker compose exec db pg_restore -U jipfit -d jipfit --no-owner --no-privileges --exit-on-error --single-transaction /tmp/jipfit.dump
docker compose exec db rm /tmp/jipfit.dump
```

**5. 수 확인.** `MANIFEST.json`의 `db` 값과 같아야 합니다.

```powershell
docker compose exec db psql -U jipfit -d jipfit -c "SELECT (SELECT count(*) FROM complexes) AS complexes, (SELECT count(*) FROM trades) AS trades, (SELECT count(*) FROM complex_lifecycle_fingerprints) AS fingerprints;"
```

**6. 서비스 올리기.** 06:00 전후(05:30~07:30 KST)는 피합니다.

```powershell
docker compose --profile updates up -d --build --wait api web
```

**7. 로컬 검증과 공개 전환.** 먼저 복원한 PC에서 아래 검증을 통과해야 합니다. 예비 PC만 준비할 때는 여기서 멈추고 두 PC의 DB가 달라지지 않도록 예비 PC의 updater도 기동하지 않습니다.

```powershell
docker compose exec api python verify_service.py http://web
```

공개 서버를 옮길 때는 이전 PC의 updater와 `tunnel-named`를 중지하고, 새 PC의 `.env`에 현재 유효한 `CLOUDFLARE_TUNNEL_TOKEN`이 있는지 확인합니다. 서로 다른 DB를 쓰는 두 PC가 같은 터널로 동시에 응답하지 않게 합니다. 고정 호스트와 Pages 설정은 유지합니다.

```powershell
docker compose --profile updates up -d --build --no-deps updater
docker compose -f compose.yaml -f compose.named-tunnel.yaml --profile updates up -d --no-deps tunnel-named
pwsh -NoProfile -File .\operations\check-pages.ps1
python operations\verify_public.py
```

2026-11-28에 첫 백업(`jipfit-backup-20261128-231810`)의 덤프를 빈 PostgreSQL 18에 복원해 단지 9,286, 실거래 1,448,994, 지문 9,219, 계정 3, 단지별 시설 9,286행이 그대로인 것을 확인했습니다.
