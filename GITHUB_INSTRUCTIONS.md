# GitHub Upload Instructions

Since the `gh` command-line tool is not configured, you need to manually push your code to GitHub.

## Step 1: Create a Repository on GitHub
1. Go to [https://github.com/new](https://github.com/new).
2. Enter a repository name (e.g., `tdl-downloader`).
3. Set visibility to **Public** or **Private**.
4. Do **not** initialize with README, .gitignore, or license (we already have them).
5. Click **Create repository**.

## Step 2: Push Your Code
Copy the commands shown on GitHub under "…or push an existing repository from the command line" and run them in your terminal (inside the project folder):

```bash
git remote add origin https://github.com/YOUR_USERNAME/tdl-downloader.git
git branch -M main
git push -u origin main
```

Replace `YOUR_USERNAME` with your GitHub username.

## Step 3: Done!
Your code is now on GitHub.
