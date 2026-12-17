# Gurebalı Dr. Vassaf

Static copy of the family blog, ready for GitHub Pages. Post addresses and publication dates are unchanged. The original Blogger pages are kept in `original/` (filenames that contained `?` are stored there with `_` instead, because GitHub cannot store `?` in a path). Comments from those pages are on the posts themselves.

Photos are saved under `media/` so the site does not depend on Blogger staying online.

## Publish on GitHub Pages

1. Create an empty repository on GitHub. Do not add a README there, or the first push will need a pull.
2. In this folder:

```bash
git init
git add .
git commit -m "Publish the family archive on GitHub Pages."
git branch -M main
git remote add origin https://github.com/USERNAME/REPO.git
git push -u origin main
```

3. On GitHub, open **Settings → Pages**. Under **Build and deployment**, choose **Deploy from a branch**. Branch: `main`. Folder: `/ (root)`. Save.

After that, `make push` rebuilds the site, commits when something changed, and pushes `main`.

The site will be at `https://USERNAME.github.io/REPO/`. Links are relative, so this works whether the repository is a project site or a user site (`USERNAME.github.io`).

`.nojekyll` is included so GitHub serves these files as they are.

## Rebuild

`make build` reads `original/` and writes the site again. It does not change `original/`. `make serve` opens a local preview at http://127.0.0.1:8765/.
