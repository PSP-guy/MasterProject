using System;
using System.IO;
using System.Text;
using System.Windows;

namespace BD2SaveEditor
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string urlArg = null;
            bool help = false;
            bool version = false;
            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    string a = args[i];
                    if (a == "--help" || a == "-h" || a == "/?") help = true;
                    else if (a == "--version" || a == "-v") version = true;
                    else if (a == "--url" && i + 1 < args.Length) urlArg = args[++i];
                }
            }
            // --help / --version 不创建窗口：便于脚本与构建后的冒烟验证。
            if (help) { WriteStdout(BuildHelpText()); return 0; }
            if (version) { WriteStdout("BD2SaveEditor " + AppInfo.Version + "\n"); return 0; }

            AppDomain.CurrentDomain.UnhandledException += delegate(object s, UnhandledExceptionEventArgs e)
            {
                WriteCrashLog(Convert.ToString(e.ExceptionObject));
            };
            try
            {
                Application app = new Application();
                app.ShutdownMode = ShutdownMode.OnMainWindowClose;
                app.DispatcherUnhandledException += delegate(object s, System.Windows.Threading.DispatcherUnhandledExceptionEventArgs e)
                {
                    WriteCrashLog(e.Exception != null ? e.Exception.ToString() : "unknown dispatcher exception");
                    try
                    {
                        MessageBox.Show(
                            "存档修改器遇到未处理异常：\n" + (e.Exception != null ? e.Exception.Message : "unknown") +
                            "\n\n详情已写入 " + Path.Combine(AppSettings.DataDir, "crash.log"),
                            "BD2SaveEditor 错误", MessageBoxButton.OK, MessageBoxImage.Error);
                    }
                    catch { }
                    e.Handled = true;
                    try { app.Shutdown(1); } catch { }
                };
                MainWindow win = new MainWindow(urlArg);
                app.Run(win);
                return 0;
            }
            catch (Exception ex)
            {
                WriteCrashLog(ex.ToString());
                try
                {
                    MessageBox.Show(
                        "存档修改器初始化失败：\n" + ex.Message +
                        "\n\n详情已写入 " + Path.Combine(AppSettings.DataDir, "crash.log"),
                        "BD2SaveEditor 错误", MessageBoxButton.OK, MessageBoxImage.Error);
                }
                catch { }
                return 1;
            }
        }

        private static void WriteCrashLog(string text)
        {
            try
            {
                Directory.CreateDirectory(AppSettings.DataDir);
                File.WriteAllText(Path.Combine(AppSettings.DataDir, "crash.log"), text ?? "", Encoding.UTF8);
            }
            catch { }
        }

        // winexe 没有自己的控制台；直接向标准输出写 UTF-8 字节，避免中文在管道/重定向时变成 '?'。
        private static void WriteStdout(string text)
        {
            try
            {
                byte[] data = new UTF8Encoding(false).GetBytes(text ?? "");
                using (Stream s = Console.OpenStandardOutput())
                {
                    s.Write(data, 0, data.Length);
                    s.Flush();
                }
            }
            catch { }
        }

        private static string BuildHelpText()
        {
            StringBuilder sb = new StringBuilder();
            sb.AppendLine("BD2SaveEditor " + AppInfo.Version + " - 棕色尘埃2 本地私服存档修改器（WPF 独立版）");
            sb.AppendLine("");
            sb.AppendLine("用法:");
            sb.AppendLine("  BD2SaveEditor.exe [--url http://127.0.0.1:8899]");
            sb.AppendLine("  BD2SaveEditor.exe --version");
            sb.AppendLine("  BD2SaveEditor.exe --help");
            sb.AppendLine("");
            sb.AppendLine("说明:");
            sb.AppendLine("  * 图形界面通过本机服务端 Admin API（默认 http://127.0.0.1:8899）登录管理员后操作；");
            sb.AppendLine("    若服务端未运行，界面会提示先通过 BD2Launcher.exe 或 server\\server_ctrl.ps1 启动。");
            sb.AppendLine("  * 多用户场景（admin + alice 等）需在界面顶部「目标玩家」选择目标；默认选中");
            sb.AppendLine("    唯一玩家账号，存在多个玩家时必须显式选择（不会默认改管理员自己的存档）。");
            sb.AppendLine("  * 每次写操作前自动创建服务端 baseline 数据库快照（失败即中止），写入后读回校验；");
            sb.AppendLine("    全部写操作都需要二次确认。");
            sb.AppendLine("  * 本工具不保存明文密码；仅在勾选「记住会话」时用 Windows DPAPI 加密保存会话 Cookie");
            sb.AppendLine("    （位置：" + AppSettings.FilePath + "）。");
            sb.AppendLine("  * 离线 SQLite 直改请使用命令行：python server\\tools\\save_editor.py --offline --help。");
            return sb.ToString();
        }
    }
}
