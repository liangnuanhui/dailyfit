<div align="center">

# 🌿 DailyFit

### 把收藏夹里的健身视频，变成每天真正完成的训练。

整理 YouTube 和 B 站的跟练视频，安排自己的训练计划，记录每次完成，慢慢看到坚持带来的变化。

[**在线体验 DailyFit →**](https://dailyfit.cc/?utm_source=github) · [English](README.md) · [反馈问题](https://github.com/liangnuanhui/dailyfit/issues)

[![在线体验](https://img.shields.io/badge/在线体验-dailyfit.cc-235c3a?style=flat-square&logo=googlechrome&logoColor=white)](https://dailyfit.cc/?utm_source=github)
[![GitHub stars](https://img.shields.io/github/stars/liangnuanhui/dailyfit?style=flat-square)](https://github.com/liangnuanhui/dailyfit/stargazers)
[![GitHub issues](https://img.shields.io/github/issues/liangnuanhui/dailyfit?style=flat-square)](https://github.com/liangnuanhui/dailyfit/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="public-docs/assets/dailyfit-desktop-dark.png">
  <img src="public-docs/assets/dailyfit-desktop-light.png" alt="DailyFit 桌面端今日训练首页" width="100%">
</picture>

</div>

[一周跟练课表模板](https://dailyfit.cc/week.html?utm_source=github) · [B 站视频导入](https://dailyfit.cc/bilibili.html?utm_source=github) · [YouTube 排课](https://dailyfit.cc/youtube.html?utm_source=github) · [打卡与周回顾](https://dailyfit.cc/review.html?utm_source=github)

## 为什么做 DailyFit？

收藏了几十个跟练视频，真正准备运动时，却还是要重新想今天练哪个、练多久、上周到底完成了什么。

DailyFit 想做的事很简单：让你的收藏，变成今天可以直接开始的一节课。

- **把跟练视频收进一个片库。** 支持 YouTube 与 B 站视频、播放列表、合集和收藏夹。
- **每天告诉你练什么。** 用跟练中的片单自动排课，不用每次从收藏夹里临时挑。
- **计划可以改，记录不会乱。** 今天想休息、把课换到另一天，或者有空时把两天的课并在一起练，都可以调整。
- **只记录真正完成的训练。** 打卡、加练、备注体感，再按周和按月回顾训练时长与次数。

## 核心功能

| | 功能 | 能帮你做什么 |
|---|---|---|
| 📚 | **YouTube + B 站片库** | 导入单集、Playlist、B 站合集和收藏夹，补全课程时长，统一管理。 |
| 🗓️ | **可调整的训练日历** | 提前安排多周训练；临时加班、出差或想休息时，交换、顺延、并课都方便。 |
| 🎯 | **今日训练** | 一页看清今天的主课、已安排的加练和接下来的课程，打开就能练。 |
| 🔁 | **灵活的轮转排课** | 多条轨道轮流练、侧重一个片单，或者自己排这一遍；改计划时保留已完成的历史。 |
| ✅ | **训练打卡** | 标记完成、写备注、记录体感评分，还可以单独记加练。 |
| 📈 | **进度回顾** | 查看本周、本月和自选时段的训练时长、次数趋势与课程关键词统计。 |
| ⏱️ | **悬浮训练计时器** | 跟练时随手计时，手机端自动避让底部导航。 |
| 🌗 | **浅色与深色主题** | 自动跟随系统，也可以手动选择喜欢的主题。 |

## 怎么用

1. **添加跟练视频。** 粘贴 YouTube 或 B 站链接，或导入整个 Playlist / 合集。
2. **安排训练计划。** 选择片单的轮转方式，在日历上按自己的节奏调整。
3. **按今天的课训练。** 打开主课跟练，练完回来打个卡。
4. **回顾坚持的成果。** 在回顾页查看训练时长和次数变化。

<div align="center">
  <img src="public-docs/assets/dailyfit-mobile-light.png" alt="DailyFit 手机端首页，底部固定导航与悬浮计时器" width="320">
  <p><em>手机端采用底部导航栏，训练计时器随手可用。</em></p>
</div>

## 反馈与建议

如果你在使用中遇到问题，或者希望 DailyFit 增加某个功能：

- [提交 Issue](https://github.com/liangnuanhui/dailyfit/issues/new/choose)，描述你在哪个页面操作、原本期待什么、实际发生了什么。
- 公开 Issue 中请不要填写账号密码、登录凭据或个人训练数据。

## 相关链接

- **在线使用：** <https://dailyfit.cc/?utm_source=github>
- **English:** [README.md](README.md)
- **问题与功能建议：** <https://github.com/liangnuanhui/dailyfit/issues>

---

## 本地运行

想先看看示例计划，可以打开 [DailyFit](https://dailyfit.cc/?utm_source=github) 选择「先逛逛，免登录体验」。要在本机运行，请安装 Python 3.14，在项目根目录执行以下命令。

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m app
```

打开 <http://127.0.0.1:8765>。默认使用本地免登录模式。对外提供服务前，请先配置登录和 HTTPS。详见[开发与部署指南](DEVELOPMENT.md)。

## 许可证

DailyFit 采用 [Apache License 2.0](LICENSE)。YouTube 和 B 站视频的权利归各自权利人所有。
