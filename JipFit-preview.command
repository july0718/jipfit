#!/bin/bash
# User-launched local preview. This file is not part of the public deployment.
set -e
launch_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
runtime_root="${HOME}/.cache/codex-runtimes/codex-primary-runtime/dependencies"
if [ -x "$runtime_root/node/bin/node" ]; then
  export PATH="$runtime_root/node/bin:$PATH"
fi
trap 'printf "\n실행을 마쳤습니다. 오류가 있으면 이 창의 내용을 알려주세요.\n"; read -r -p "Enter를 누르면 닫습니다. "' EXIT
cd "$launch_dir/frontend"
printf '\n집핏 수정 화면을 준비합니다. 첫 실행은 패키지 설치에 시간이 걸릴 수 있어요.\n'
if [ ! -x node_modules/.bin/esbuild ]; then
  if command -v npm >/dev/null 2>&1; then
    npm install --include=dev --ignore-scripts --no-audit --no-fund
  elif [ -x "$runtime_root/bin/fallback/pnpm" ]; then
    "$runtime_root/bin/fallback/pnpm" install --prod=false --ignore-scripts --no-frozen-lockfile
  elif command -v pnpm >/dev/null 2>&1; then
    pnpm install --prod=false --ignore-scripts --no-frozen-lockfile
  else
    printf '패키지 설치 도구를 찾지 못했습니다. 이 창을 그대로 두고 알려주세요.\n'
    exit 1
  fi
fi
printf '\nesbuild 실행 파일을 확인합니다.\n'
./node_modules/.bin/esbuild --version
printf '\n실제 React 수정본을 빌드합니다.\n'
./node_modules/.bin/esbuild app.jsx --bundle --minify --outfile=dist/app.js
printf '\n브라우저를 엽니다. 이 창을 닫으면 확인 서버가 종료됩니다.\n'
LOCAL_PREVIEW=1 OPEN_PREVIEW=1 API_ORIGIN=https://jipfit-48v.pages.dev PORT=5174 node dev-server.mjs
