# Lumi 生图
本地桥接插件，调用已授权的 Codex OAuth 提供商的公开 generate_image 方法，不读取或复制授权令牌
接口文档：https://github.com/RhoninSeiei/astrbot_plugin_codex_oauth_plug/blob/main/docs/API.md
- /画图 描述：文字生成一张图片
- /生图状态：检查能力和任务状态，不发起生成请求
- lumi_generate_image：聊天模型可调用的同一生图入口
- 精确私人会话白名单，同时一个任务，最长等待 240 秒
- 初始版本不支持参考图编辑；实际能力依赖账号权限和上游服务
- 图片由 OAuth 插件保存，本插件不删除文件
- 重载取消进行中的任务，任务和状态不跨进程保存
- 安装包包含用户自己的会话标识，仅供该用户服务器部署
