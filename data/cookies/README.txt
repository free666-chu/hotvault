HotVault Cookie 使用说明
=======================

什么时候需要 Cookie：
- 网站要求登录才能看正文/附件/视频
- 需要付费账号权限（仅导出你自己已登录、有权访问的会话）
- 遇到验证码：先在浏览器里手动完成验证，再导出 Cookie

怎么导出（Chrome / Edge）：
1. 浏览器安装开源扩展「Get cookies.txt LOCALLY」
   https://github.com/kairi003/Get-cookies.txt-LOCALLY
2. 打开目标网站并登录（如果弹出验证码先手动完成）
3. 点击扩展图标 -> Export -> 选择 Netscape 格式
4. 把文件保存为 HotVault\data\cookies\cookies.txt
   （也可以在「系统设置 -> 爬虫与采集设置」里填写别的文件路径）

说明：
- 抓页面（Scrapling 隐身浏览器）、yt-dlp 下载音视频、curl_cffi 下载普通附件都会自动读取该文件。
- 也可以在设置页选择「读取本机浏览器 Cookie」，由 yt-dlp 直接读 Edge/Chrome 的登录态
  （读 Chrome/Edge 前请先关闭浏览器）。
- 仅用于你有权访问的内容；DRM 加密内容不提供破解。
