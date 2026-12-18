<div align="center">

# 🌿 DailyFit

### Turn saved workout videos into a routine you'll actually follow.

Organize YouTube and Bilibili workouts into a personal training plan, check off each session, and see your progress build over time.

[**Try DailyFit online →**](https://dailyfit.cc/?utm_source=github) · [简体中文](README.zh-CN.md) · [Report an issue](https://github.com/liangnuanhui/dailyfit/issues)

[![Live site](https://img.shields.io/badge/live-dailyfit.cc-235c3a?style=flat-square&logo=googlechrome&logoColor=white)](https://dailyfit.cc/?utm_source=github)
[![GitHub stars](https://img.shields.io/github/stars/liangnuanhui/dailyfit?style=flat-square)](https://github.com/liangnuanhui/dailyfit/stargazers)
[![GitHub issues](https://img.shields.io/github/issues/liangnuanhui/dailyfit?style=flat-square)](https://github.com/liangnuanhui/dailyfit/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="public-docs/assets/dailyfit-desktop-dark.png">
  <img src="public-docs/assets/dailyfit-desktop-light.png" alt="DailyFit desktop workout dashboard" width="100%">
</picture>

</div>

[Weekly planner (中文)](https://dailyfit.cc/week.html?utm_source=github) · [Bilibili guide](https://dailyfit.cc/bilibili.html?utm_source=github) · [YouTube guide](https://dailyfit.cc/youtube.html?utm_source=github) · [Workout review](https://dailyfit.cc/review.html?utm_source=github)

## Why DailyFit?

You've saved dozens of workouts. When it's time to exercise, you still have to decide which video to open, whether it fits your schedule, and what you completed last week.

DailyFit turns that collection into a plan for today.

- **Collect workouts in one library.** Bring together YouTube and Bilibili videos, playlists, and collections.
- **Get a workout for today.** Build a rotating schedule from your saved workouts instead of choosing from scratch every time.
- **Change plans without breaking your history.** Take a rest day, swap sessions, move a workout to another day, or combine two days when you have more time.
- **See what you've actually finished.** Check off workouts, add bonus sessions, and review your minutes and session count over the weeks.

## Features

| | Feature | What it helps you do |
|---|---|---|
| 📚 | **YouTube + Bilibili library** | Add single videos, playlists, Bilibili collections, and favorites, then complete missing durations. |
| 🗓️ | **Adaptive training calendar** | Plan weeks ahead and move sessions between days. Reschedule around travel, rest days, or a busy evening. |
| 🎯 | **Today's workout** | Open one focused dashboard with today's main session, bonus workouts, and what's coming next. |
| 🔁 | **Flexible rotations** | Alternate tracks, focus on one program, or arrange a round yourself. Keep completed history intact when the plan changes. |
| ✅ | **One-tap workout log** | Mark sessions complete, add a note, log how the session felt, and record extra workouts. |
| 📈 | **Progress review** | Review weekly and monthly totals, recent training trends, and keyword summaries from your workouts. |
| ⏱️ | **Floating workout timer** | Keep work and rest intervals handy while you follow along, including a compact mobile layout. |
| 🌗 | **Light and dark themes** | Choose a comfortable appearance or follow your system setting. |

## How it works

1. **Add your workout videos.** Paste a YouTube or Bilibili link or import a playlist.
2. **Build your schedule.** Choose how your saved programs rotate and adjust the calendar when your week changes.
3. **Train and check in.** Open today's session, follow along, then record that you finished.
4. **Look back.** Watch your consistency and training time take shape in Review.

<div align="center">
  <img src="public-docs/assets/dailyfit-mobile-light.png" alt="DailyFit mobile dashboard with bottom navigation and floating timer" width="320">
  <p><em>DailyFit adapts to your phone with a bottom navigation bar and a floating timer.</em></p>
</div>

## A note on language

The app currently uses Simplified Chinese. To explore a sample plan without signing in, open [DailyFit](https://dailyfit.cc/?utm_source=github) and choose **先逛逛，免登录体验**. Use **片库** for your library, **计划** for your calendar, and **回顾** for progress.

## Run locally

From the repository root, use Python 3.14 on macOS or Linux.

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app
```

Open <http://127.0.0.1:8765>. The local app starts with an empty library and stores your data in SQLite. Install `yt-dlp` for YouTube metadata. Configure authentication and HTTPS before exposing the app to the internet.

Make sure Node.js is on your PATH, then run `.venv/bin/python -m tests.run`.

## License

DailyFit is licensed under the [Apache License 2.0](LICENSE). Videos linked from YouTube and Bilibili belong to their respective rights holders.

## Feedback and ideas

DailyFit is shaped by real training routines. If something feels confusing, a workout source isn't importing correctly, or you have an idea for a feature:

- [Open an issue](https://github.com/liangnuanhui/dailyfit/issues/new/choose) to report a bug or suggest an improvement.
- Include the page you were using, what you expected, and what happened instead.

Please keep personal account details and workout data out of public issues.

## Links

- **Live app:** <https://dailyfit.cc/?utm_source=github>
- **中文说明:** [README.zh-CN.md](README.zh-CN.md)
- **Issues and feature requests:** <https://github.com/liangnuanhui/dailyfit/issues>

---

[Development and deployment guide (Chinese)](DEVELOPMENT.md) · [Design guidelines](docs/DESIGN.md)
