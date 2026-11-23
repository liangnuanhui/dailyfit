# ForgeBoard 公开运营：接入调研

核对日期：2026-11-11。ForgeBoard 由站主运营，源码仓库保持私有。首批用户面向中国大陆，优先验证电脑和平板上的注册、B 站课程导入和打卡。实施顺序见[公开运营内测计划](2026-11-11-public-site-plan.md)。

## 现有账号基础

- 已有 Google 和 GitHub 登录。现有的站主口令只登录到站主账号，不是给新用户分配密码的入口。Google 登录和导入 YouTube 视频是两件事，导入公开视频不要求用户用 Google 登录。
- SQLite 已按 `user_id` 隔离片库、排课和训练记录。`identities` 将第三方身份关联到内部账号。计划继续用同一个 `user_id` 承载一个人的数据，手机号、微信、Google 和 GitHub 都可绑定到它。
- 昵称可以重复，两个人可以都叫 `Frank`。一项已验证的登录身份只能关联一个账号。微信和手机号的新增绑定从已经登录的账号内发起，不能用昵称推断两个账号是同一人，也不能把已经属于别人账号的身份重新指过去。

代码参考：[账号路由](../../app/api/auth.py)、[身份表](../../app/db.py)、[双账号隔离测试](../../tests/test_multiuser.py)。

## 微信：用网站应用扫码登录

普通网页走[微信开放平台](https://open.weixin.qq.com/)的「网站应用」和微信登录权限。用户扫码同意，ForgeBoard 后端用微信返回的授权码换取身份；第一次由 ForgeBoard 创建账号，再次登录查回原账号。实现这条流程不需要另建微信小程序。 [腾讯云 PC 微信登录](https://cloud.tencent.com/document/product/1441/62649) · [腾讯云微信开放平台登录流程](https://docs.cloudbase.net/authentication-v2/method/wechat-login)

| 信息 | 网页扫码是否可取 | ForgeBoard 用法 |
| --- | --- | --- |
| `OpenID` | 可取，是该微信用户在这个应用下的标识 | 用「微信应用 ID＋OpenID」关联内部 `user_id` |
| `UnionID` | 由微信在满足相应条件时返回 | 首版只有一个微信网站应用，不把它作为登录或合并账号的前提 |
| 加好友用的微信号 | 网页授权不返回 | 不收集，不要求用户输入 |
| 微信绑定的手机号 | 普通网站扫码授权不返回 | 用户要添加手机号登录时，另做短信验证 |

腾讯云的[微信授权登录说明](https://cloud.tencent.com/document/product/1441/68675)列了身份和可选的昵称、头像等资料。[微信小程序登录说明](https://cloud.tencent.com/document/product/1441/68677)另有取得手机号的 `phone_code`，属于小程序能力，不用于本项目的普通网页。

**费用更正：** 之前引用的 [腾讯云微搭旧 PDF](https://main.qcloudimg.com/raw/document/product/pdf/1301_57323_cn.pdf)面向小程序，里面的 ¥300 是旧的资质认证资料。它不能证明 ForgeBoard 的网站应用现在必须交 ¥300，也不能证明需要每年续费。现行费用和是否续审尚未确认，不纳入预算。

**站主待确认：** 在微信开放平台打开「管理中心 → 网站应用 → 创建网站应用」，查看是否接受自己的运营主体、`workout.251125.xyz` 需要哪些域名或备案材料、微信登录权限的认证费及续审要求。先记录结果；具备条件再提交网站资料和授权回调域。平台审核尚未通过前，微信登录不作为内测前提。

## 短信：阿里云号码认证服务的「短信认证」

阿里云把「短信认证（API 版）」放在号码认证服务 PNVS 下，支持个人开发者使用平台签名和模板。ForgeBoard 的后端调用发送及核验接口，原则上不用另买云主机。是否能从当前 VPS 稳定收发验证码，仍要实测。这次只考虑中国大陆 `+86` 手机号。 [个人开发者接入指南](https://help.aliyun.com/zh/pnvs/use-cases/sms-verify-for-individual-developers)

截至核对日，官方价目表上，月用量不超过 1,000 次时按量价为 **¥0.06/次**，100 次约 ¥6，1,000 次约 ¥60；1,000 次套餐为 ¥54。按运营商回执计费，回执失败不收发送费，核验免费。成功发送后，即使用户没有完成注册，也计入发送费用。套餐耗尽后仍可转按量计费，内测先按量。 [官方定价](https://help.aliyun.com/zh/pnvs/product-overview/product-pricing) · [计费和产品差异](https://help.aliyun.com/zh/sms/product-overview/selection-guide-for-short-message-service-and-sms-verification-service)

接口的重发间隔默认 60 秒，还有号码级流控。攻击者仍可能轮换号码消耗额度。[普通短信服务的控制台日/月限额](https://help.aliyun.com/zh/sms/user-guide/configure-alerting-for-messages)属于另一款产品，尚未确认 PNVS 有相同的全站硬上限。因此预算应由 ForgeBoard 自己限制，先扣额度再调接口。 [PNVS 发送接口](https://help.aliyun.com/zh/pnvs/developer-reference/api-dypnsapi-2017-05-25-sendsmsverifycode)

拟定内测值：同号 60 秒内最多 1 次、每天最多 3 次；全站每天最多 50 次、每月最多 500 次，登录和绑定共用额度。按上述单价，经过该入口的短信发送预算约 **¥3/天、¥30/月**。这是按应用限制和当前单价估算的上限，不是阿里云账单保证；云端凭据泄露时要单独停用或撤销凭据。

## B 站：已有解析，生产可用性待验

现有[解析代码](../../app/providers/bilibili.py)支持单集、分 P、合集、系列和公开收藏夹。旧[交接记录](2026-09-03-handoff.md#8-已知债务)写过本地解析成功、生产 VPS 收到 HTTP 412。后续在 `rn1` 用现有解析器抽查公开样本，未复现 412，且确认从两个不同单集可解析出同一个合集。详见[链接调研与实测](2026-11-11-bilibili-import-design.md#已验证的现状)。这批样本未覆盖跨页合集，公开自动导入前仍需补验。

[哔哩哔哩开放平台](https://openhome.bilibili.com/doc)公开的[单稿件查询](https://openhome.bilibili.com/doc/4/d9554788-dcef-f139-6217-b487d41c3826)明确是查询**授权用户**的稿件，尚未确认有适用于任意 UP 主公开合集的通用接口。可以向平台询问能否获得该能力。首版另准备手动导入：一条或多条 B 站视频链接，标题可编辑、时长可空、按用户指定顺序组成片单，播放仍打开 B 站。自动解析拿不到完整合集时明确报错，不能保存半套课程并显示导入成功。
