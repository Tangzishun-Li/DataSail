#!/bin/bash
cd /Users/litz/codespace/DataSail/.worktrees/t_75f37676
for f in backend/app/main.py backend/app/models/__init__.py backend/app/models/forms.py frontend/src/App.tsx frontend/src/api/client.ts frontend/src/pages/form/FormEditorPage.tsx; do
  echo "== $f : $(grep -c '^<<<<<<<' "$f") hunks"
done
