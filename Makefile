.PHONY: build serve push

# Rebuild the site from original/. Does not change original/.
build:
	python3 build.py

# Preview at http://127.0.0.1:8765/
serve:
	python3 -m http.server 8765

# Rebuild, commit if something changed, and push the main branch.
# GitHub Pages should be set to branch main, folder / (root).
push: build
	@test -d .git || { echo "This folder is not a git repo yet. See README.md."; exit 1; }
	@git remote get-url origin >/dev/null 2>&1 || { echo "Add the GitHub remote first: git remote add origin https://github.com/USERNAME/REPO.git"; exit 1; }
	git add -A
	git diff --cached --quiet || git commit -m "Update the family archive."
	git branch -M main
	git push -u origin main
