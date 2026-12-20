// SPDX-License-Identifier: AGPL-3.0-only
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using System.Reflection;
using System.Text;

[assembly:AssemblyTitle("solosub")]
[assembly:AssemblyDescription("solosub 字幕工作台")]
[assembly:AssemblyVersion("0.2.21.0")]
[assembly:AssemblyCopyright("Copyright (C) 2026 Kylin010 · AGPL-3.0-only")]

internal static class StudioLauncher {
    [STAThread]
    static int Main(string[] args) {
        try {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string python = Path.Combine(root, @".venv\Scripts\pythonw.exe");
            string pointer = Path.Combine(root,"current.txt");
            if(File.Exists(pointer)) {
                string active = File.ReadAllText(pointer).Trim();
                if(!System.Text.RegularExpressions.Regex.IsMatch(active, @"^\d{1,6}\.\d{1,6}\.\d{1,6}-[a-f0-9]{12}$"))
                    throw new InvalidOperationException("版本记录异常，请重新运行安装包。");
                root = Path.Combine(root, "versions", active);
            }
            if(File.Exists(Path.Combine(root,"solosub-bundle.json")))
                python = Path.Combine(root, @"runtime\pythonw.exe");
            if (!File.Exists(python)) throw new InvalidOperationException(
                File.Exists(pointer) || File.Exists(Path.Combine(root,"solosub-bundle.json"))
                    ? "运行环境不完整。请重新运行 solosub 安装包修复。"
                    : "请先运行本目录中的 Setup.cmd 安装本机依赖。");
            bool guide = args.Length == 1 && args[0] == "--guide";
            bool workbench = args.Length == 1 && args[0] == "--workbench";
            var parameters = new StringBuilder("-X utf8 -B -m solosub --domestic --interactive");
            foreach (var path in args) {
                if(guide || workbench)break;
                if (!File.Exists(path)) throw new ArgumentException("请拖入本地视频或音频。命令行参数请使用 SoloSub.cmd。");
                parameters.Append(" \"").Append(Path.GetFullPath(path)).Append("\"");
            }
            var start = new ProcessStartInfo {
                FileName = python, Arguments = parameters.ToString(),
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true
            };
            start.EnvironmentVariables["PYTHONUTF8"]="1";
            start.EnvironmentVariables["OPENBLAS_NUM_THREADS"]="1";
            if (guide || workbench) start.EnvironmentVariables["SOLOSUB_OPEN_GUIDE"]=guide ? "1" : "0";
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            using(var p = Process.Start(start)) {
                if (!p.WaitForExit(8000)) return 0;
                if (p.ExitCode!=0) throw new InvalidOperationException("工作台启动失败。请重新运行安装包修复。");
            }
            return 0;
        } catch(Exception error) {
            MessageBox.Show(error.Message,"solosub",MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
