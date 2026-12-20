// SPDX-License-Identifier: AGPL-3.0-only
// solosub Windows per-user single-file installer (.NET Framework 4.5+ WinForms).
// Compiled alongside generated BuildMeta.cs by tools/package_windows.py using system csc.exe.
// Never requires admin privileges, never touches Premiere Pro or Adobe registry, never shows console windows.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace SoloSubSetup
{
    internal static class NativeShortcut
    {
        [ComImport]
        [Guid("00021401-0000-0000-C000-000000000046")]
        private class ShellLink { }

        [ComImport]
        [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        [Guid("000214F9-0000-0000-C000-000000000046")]
        private interface IShellLinkW
        {
            void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile, int cchMaxPath, IntPtr pfd, int fFlags);
            void GetIDList(out IntPtr ppidl);
            void SetIDList(IntPtr pidl);
            void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName, int cchMaxName);
            void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
            void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cchMaxPath);
            void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
            void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs, int cchMaxPath);
            void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
            void GetHotkey(out short pwHotkey);
            void SetHotkey(short wHotkey);
            void GetShowCmd(out int piShowCmd);
            void SetShowCmd(int iShowCmd);
            void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath, int cchIconPath, out int piIcon);
            void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath, int iIcon);
            void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel, int dwReserved);
            void Resolve(IntPtr hwnd, int fFlags);
            void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
        }

        public static string CreateDesktopShortcut(string launcherPath)
        {
            string desktop = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            if (string.IsNullOrWhiteSpace(desktop) || !Directory.Exists(desktop))
            {
                throw new InvalidOperationException("找不到当前用户的桌面目录。");
            }
            string linkPath = Path.Combine(desktop, "solosub.lnk");
            string workDir = Path.GetDirectoryName(launcherPath) ?? desktop;

            var link = (IShellLinkW)new ShellLink();
            try
            {
                link.SetPath(launcherPath);
                link.SetWorkingDirectory(workDir);
                link.SetDescription("solosub 字幕工作台");
                link.SetIconLocation(launcherPath, 0);
                var file = (IPersistFile)link;
                file.Save(linkPath, false);
            }
            finally
            {
                Marshal.FinalReleaseComObject(link);
            }
            return linkPath;
        }
    }

    internal sealed class SubReadStream : Stream
    {
        private readonly Stream _inner;
        private readonly long _offset;
        private readonly long _length;
        private long _position;

        public SubReadStream(Stream inner, long offset, long length)
        {
            if (inner == null) throw new ArgumentNullException("inner");
            if (!inner.CanRead || !inner.CanSeek) throw new ArgumentException("Stream must be readable and seekable.");
            if (offset < 0 || length < 0 || offset + length > inner.Length)
                throw new ArgumentOutOfRangeException("length", "安装包内嵌数据范围无效。");
            _inner = inner;
            _offset = offset;
            _length = length;
            _position = 0;
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return _length; } }

        public override long Position
        {
            get { return _position; }
            set { Seek(value, SeekOrigin.Begin); }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            if (_position >= _length) return 0;
            long remaining = _length - _position;
            int toRead = (int)Math.Min(count, remaining);
            _inner.Position = _offset + _position;
            int read = _inner.Read(buffer, offset, toRead);
            _position += read;
            return read;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long target;
            switch (origin)
            {
                case SeekOrigin.Begin: target = offset; break;
                case SeekOrigin.Current: target = _position + offset; break;
                case SeekOrigin.End: target = _length + offset; break;
                default: throw new ArgumentOutOfRangeException("origin");
            }
            if (target < 0) throw new IOException("Seek before beginning of payload.");
            _position = target;
            return _position;
        }

        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }

    internal sealed class PayloadDescriptor
    {
        public string ExePath;
        public long PayloadOffset;
        public long PayloadLength;
        public string PayloadSha256;
        public string Version;
        public string VersionDirName { get { return Version + "-" + PayloadSha256.Substring(0, 12); } }
    }

    internal sealed class CommandResult
    {
        public int ExitCode;
        public string StdOut;
        public string StdErr;
        public bool TimedOut;
    }

    internal static class InstallerCore
    {
        private static readonly byte[] HeaderMagic = Encoding.ASCII.GetBytes("SOLOSUBPKG01");
        private const int HeaderSize = 128;
        private static readonly Regex VersionDirRegex = new Regex(@"^(\d{1,6})\.(\d{1,6})\.(\d{1,6})-[a-f0-9]{12}$", RegexOptions.Compiled);
        private static readonly Regex SemverRegex = new Regex(@"^(\d{1,6})\.(\d{1,6})\.(\d{1,6})$", RegexOptions.Compiled);

        public static string DefaultDirectory()
        {
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrWhiteSpace(local))
            {
                local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            }
            if (string.IsNullOrWhiteSpace(local))
            {
                throw new InvalidOperationException("无法定位当前用户的 LocalAppData 目录。");
            }
            return Path.Combine(Path.GetFullPath(local), "solosub");
        }

        // This is only a preflight for the wait screen. Activation independently
        // checks the old file hashes and the opt-in record before replacing CEP.
        internal static bool ManagedPanelPresent()
        {
            try
            {
                string roaming = Environment.GetEnvironmentVariable("APPDATA");
                if (String.IsNullOrWhiteSpace(roaming))
                    roaming = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
                if (!Path.IsPathRooted(roaming)) return false;
                string panel = Path.Combine(roaming, "Adobe", "CEP", "extensions", "studio.solosub.premiere");
                string state = Path.Combine(DefaultDirectory(), "premiere.json");
                if (!Directory.Exists(panel) || File.Exists(Path.Combine(panel, "local.json"))
                        || !File.Exists(state) || IsReparsePoint(state) || new FileInfo(state).Length > 65536)
                    return false;
                string record = File.ReadAllText(state, Encoding.UTF8);
                return Regex.IsMatch(record, "\"opted_in\"\\s*:\\s*true\\b")
                    && Regex.IsMatch(record, "\"id\"\\s*:\\s*\"studio\\.solosub\\.premiere\"");
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        internal static bool PremiereActive()
        {
            Process[] hosts = Process.GetProcessesByName("Adobe Premiere Pro");
            foreach (Process host in hosts) host.Dispose();
            return hosts.Length > 0;
        }

        public static string GetUserBaseDir()
        {
            string fallback = DefaultDirectory();
            string path = Path.Combine(fallback, "install-location.txt");
            try
            {
                if (File.Exists(path) && !IsReparsePoint(path) && new FileInfo(path).Length <= 32768)
                    return NormalizeDirectory(File.ReadAllText(path, Encoding.UTF8));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (ArgumentException) { }
            return fallback;
        }

        public static string NormalizeDirectory(string input)
        {
            string value = Environment.ExpandEnvironmentVariables((input ?? "").Trim().Trim('"')).Replace('/', '\\');
            if (!Regex.IsMatch(value, @"^[A-Za-z]:\\") || value.IndexOf(':', 2) >= 0)
                throw new ArgumentException(@"请输入完整的本机路径，例如 D:\应用\solosub。");
            foreach (string part in value.Substring(3).Split('\\'))
            {
                if (part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || part.EndsWith(".") ||
                    part.EndsWith(" ") || Regex.IsMatch(part, @"^(?:CON|AUX|NUL|PRN|COM\d|LPT\d)(?:\.|$)", RegexOptions.IgnoreCase))
                    throw new ArgumentException("文件夹名称无效，请重新选择安装位置。");
            }
            string full = Path.GetFullPath(value);
            if (full.Length == 3) return Path.Combine(full, "solosub");
            return full.TrimEnd('\\');
        }

        public static string PickedDirectory(string selected)
        {
            string full = NormalizeDirectory(selected);
            if (Path.GetFileName(full).Equals("solosub", StringComparison.OrdinalIgnoreCase) ||
                File.Exists(Path.Combine(full, "current.txt"))) return full;
            // A selected application library keeps its other programs separate.
            if (Directory.Exists(full))
                using (var items = Directory.EnumerateFileSystemEntries(full).GetEnumerator())
                    if (items.MoveNext()) return Path.Combine(full, "solosub");
            return full;
        }

        public static void CheckDirectory(string baseDir, string version)
        {
            if (!Directory.Exists(Path.GetPathRoot(baseDir)))
                throw new InvalidOperationException("找不到这个磁盘。请连接磁盘或重新选择安装位置。");
            EnsureNoReparseAncestors(baseDir, null);
            if (File.Exists(baseDir))
                throw new InvalidOperationException("这里已有同名文件，请选择文件夹。");
            if (CheckExistingActiveVersion(baseDir, version) != null) return;
            foreach (string item in new[] { "solosub.exe", "versions", "current.txt", "previous.txt",
                                             "solosub-bundle.json", ".activation.lock" })
            {
                string file = Path.Combine(baseDir, item);
                if (File.Exists(file) || Directory.Exists(file))
                    throw new InvalidOperationException("此处已有同名文件或其他程序。请选择空文件夹，原文件会保留。");
            }
        }

        public static long FindPeSectionEnd(Stream stream)
        {
            stream.Position = 0;
            using (var reader = new BinaryReader(stream, Encoding.ASCII, true))
            {
                if (stream.Length < 0x40) throw new InvalidDataException("安装程序文件不完整。");
                if (reader.ReadUInt16() != 0x5A4D) throw new InvalidDataException("无效的可执行文件头。");
                stream.Position = 0x3C;
                uint peOffset = reader.ReadUInt32();
                if (peOffset + 24 > stream.Length) throw new InvalidDataException("无效的 PE 结构。");
                stream.Position = peOffset;
                if (reader.ReadUInt32() != 0x00004550) throw new InvalidDataException("无效的 PE 签名。");
                reader.ReadUInt16(); // Machine
                ushort sectionCount = reader.ReadUInt16();
                reader.ReadUInt32(); // TimeDateStamp
                reader.ReadUInt32(); // PointerToSymbolTable
                reader.ReadUInt32(); // NumberOfSymbols
                ushort optionalHeaderSize = reader.ReadUInt16();
                reader.ReadUInt16(); // Characteristics

                long sectionTableOffset = peOffset + 24 + optionalHeaderSize;
                long endOfSections = 0;
                for (int i = 0; i < sectionCount; i++)
                {
                    long entryOffset = sectionTableOffset + i * 40L;
                    if (entryOffset + 40 > stream.Length) throw new InvalidDataException("PE 节表损坏。");
                    stream.Position = entryOffset + 16;
                    uint sizeOfRawData = reader.ReadUInt32();
                    uint pointerToRawData = reader.ReadUInt32();
                    if (sizeOfRawData > 0)
                    {
                        long end = (long)pointerToRawData + sizeOfRawData;
                        if (end > endOfSections) endOfSections = end;
                    }
                }
                if (endOfSections <= 0 || endOfSections > stream.Length)
                    throw new InvalidDataException("未能识别安装包数据起始位置。");
                return endOfSections;
            }
        }

        public static PayloadDescriptor InspectSelfPayload()
        {
            string exePath = Assembly.GetExecutingAssembly().Location;
            if (string.IsNullOrWhiteSpace(exePath) || !File.Exists(exePath))
            {
                exePath = Process.GetCurrentProcess().MainModule.FileName;
            }
            using (var fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            {
                long headerOffset = FindPeSectionEnd(fs);
                if (headerOffset + HeaderSize > fs.Length)
                {
                    throw new InvalidDataException("安装包缺少内嵌程序数据，请重新下载完整安装包。");
                }
                fs.Position = headerOffset;
                byte[] header = new byte[HeaderSize];
                int read = fs.Read(header, 0, HeaderSize);
                if (read != HeaderSize) throw new InvalidDataException("读取安装包头部失败。");

                for (int i = 0; i < HeaderMagic.Length; i++)
                {
                    if (header[i] != HeaderMagic[i])
                    {
                        throw new InvalidDataException("安装包格式标识不匹配，文件可能已损坏。");
                    }
                }

                long payloadLen = BitConverter.ToInt64(header, 16);
                string headerSha = Encoding.ASCII.GetString(header, 24, 64).Trim('\0').ToLowerInvariant();
                string headerVer = Encoding.UTF8.GetString(header, 88, 32).Trim('\0').Trim();

                if (payloadLen <= 0 || headerOffset + HeaderSize + payloadLen > fs.Length)
                {
                    throw new InvalidDataException("安装包内嵌数据长度异常，请重新下载。");
                }
                if (!Regex.IsMatch(headerSha, "^[a-f0-9]{64}$"))
                {
                    throw new InvalidDataException("安装包校验摘要格式无效。");
                }
                if (!string.Equals(headerSha, BuildMeta.PayloadSha256, StringComparison.Ordinal))
                {
                    throw new InvalidDataException("安装包元数据与编译校验值不一致。");
                }
                if (payloadLen != BuildMeta.PayloadSize)
                {
                    throw new InvalidDataException("安装包大小与预期不一致，文件可能不完整。");
                }
                if (!string.Equals(headerVer, BuildMeta.Version, StringComparison.Ordinal) || !SemverRegex.IsMatch(headerVer))
                {
                    throw new InvalidDataException("安装包版本号异常。");
                }

                return new PayloadDescriptor
                {
                    ExePath = exePath,
                    PayloadOffset = headerOffset + HeaderSize,
                    PayloadLength = payloadLen,
                    PayloadSha256 = headerSha,
                    Version = headerVer
                };
            }
        }

        public static string ComputePayloadSha256(PayloadDescriptor desc, Action<int> reportPercent)
        {
            using (var fs = new FileStream(desc.ExePath, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            using (var sha = SHA256.Create())
            {
                fs.Position = desc.PayloadOffset;
                byte[] buffer = new byte[1024 * 1024];
                long remaining = desc.PayloadLength;
                long processed = 0;
                int lastPct = -1;
                while (remaining > 0)
                {
                    int toRead = (int)Math.Min(buffer.Length, remaining);
                    int n = fs.Read(buffer, 0, toRead);
                    if (n <= 0) throw new EndOfStreamException("读取安装包内嵌压缩包提前结束。");
                    sha.TransformBlock(buffer, 0, n, null, 0);
                    remaining -= n;
                    processed += n;
                    if (reportPercent != null)
                    {
                        int pct = (int)((processed * 100L) / Math.Max(1L, desc.PayloadLength));
                        if (pct != lastPct)
                        {
                            lastPct = pct;
                            reportPercent(pct);
                        }
                    }
                }
                sha.TransformFinalBlock(new byte[0], 0, 0);
                var sb = new StringBuilder(64);
                foreach (byte b in sha.Hash) sb.Append(b.ToString("x2"));
                string actual = sb.ToString();
                if (!string.Equals(actual, desc.PayloadSha256, StringComparison.Ordinal))
                {
                    throw new InvalidDataException("安装包 SHA-256 校验失败，文件可能已损坏，请重新下载。");
                }
                return actual;
            }
        }

        public static bool IsReparsePoint(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            if (!Directory.Exists(path) && !File.Exists(path)) return false;
            FileAttributes attr = File.GetAttributes(path);
            return (attr & FileAttributes.ReparsePoint) != 0;
        }

        public static void EnsureNoReparseAncestors(string rootPath, string stopAtParent)
        {
            string full = Path.GetFullPath(rootPath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string stop = string.IsNullOrEmpty(stopAtParent)
                ? ""
                : Path.GetFullPath(stopAtParent).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            string cur = full;
            while (!string.IsNullOrEmpty(cur))
            {
                if (IsReparsePoint(cur))
                {
                    throw new InvalidOperationException("安装目录包含符号链接或重定向，已停止安装以保护本机文件。");
                }
                if (!string.IsNullOrEmpty(stop) && string.Equals(cur, stop, StringComparison.OrdinalIgnoreCase))
                {
                    break;
                }
                string parent = Path.GetDirectoryName(cur);
                if (string.IsNullOrEmpty(parent) || string.Equals(parent, cur, StringComparison.OrdinalIgnoreCase))
                    break;
                cur = parent;
            }
        }

        private static int[] ParseSemver(string v)
        {
            Match m = SemverRegex.Match(v ?? "");
            if (!m.Success) throw new InvalidOperationException("版本号格式无效。");
            return new[]
            {
                int.Parse(m.Groups[1].Value),
                int.Parse(m.Groups[2].Value),
                int.Parse(m.Groups[3].Value)
            };
        }

        public static int CompareVersions(string a, string b)
        {
            int[] va = ParseSemver(a);
            int[] vb = ParseSemver(b);
            for (int i = 0; i < 3; i++)
            {
                if (va[i] != vb[i]) return va[i].CompareTo(vb[i]);
            }
            return 0;
        }

        public static string CheckExistingActiveVersion(string baseDir, string installingVersion)
        {
            string pointer = Path.Combine(baseDir, "current.txt");
            if (!File.Exists(pointer)) return null;
            if (IsReparsePoint(pointer))
                throw new InvalidOperationException("安装记录文件异常，已停止安装。");
            string active = File.ReadAllText(pointer, Encoding.UTF8).Trim().TrimStart('\uFEFF');
            if (string.IsNullOrEmpty(active)) return null;
            Match m = VersionDirRegex.Match(active);
            if (!m.Success) return null;
            string activeDir = Path.Combine(baseDir, "versions", active);
            if (!Directory.Exists(activeDir) || !File.Exists(Path.Combine(activeDir, "solosub-bundle.json")))
            {
                return null;
            }
            string activeVer = m.Groups[1].Value + "." + m.Groups[2].Value + "." + m.Groups[3].Value;
            if (CompareVersions(activeVer, installingVersion) > 0)
            {
                throw new InvalidOperationException(
                    "已安装 v" + activeVer + "。如需回退，请在「设置 → PR 插件与更新」操作。");
            }
            return activeVer;
        }

        public static int ExtractPayloadToDirectory(PayloadDescriptor desc, string destinationDir, Action<int, string> reportProgress)
        {
            if (Directory.Exists(destinationDir) || File.Exists(destinationDir))
                throw new InvalidOperationException("解压目录已被占用，请重试。");
            Directory.CreateDirectory(destinationDir);
            string fullDest = Path.GetFullPath(destinationDir);
            if (!fullDest.EndsWith(Path.DirectorySeparatorChar.ToString(), StringComparison.Ordinal))
            {
                fullDest += Path.DirectorySeparatorChar;
            }

            int extractedFiles = 0;
            using (var fs = new FileStream(desc.ExePath, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete))
            using (var sub = new SubReadStream(fs, desc.PayloadOffset, desc.PayloadLength))
            using (var archive = new ZipArchive(sub, ZipArchiveMode.Read, true, Encoding.UTF8))
            {
                long totalBytes = 0;
                foreach (var entry in archive.Entries)
                {
                    if (!string.IsNullOrEmpty(entry.Name)) totalBytes += Math.Max(0, entry.Length);
                }
                if (totalBytes <= 0) throw new InvalidDataException("安装包内嵌内容为空。");

                long doneBytes = 0;
                int lastPct = -1;
                byte[] copyBuf = new byte[256 * 1024];

                foreach (var entry in archive.Entries)
                {
                    string rawName = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                    if (string.IsNullOrEmpty(rawName)) continue;
                    if (Path.IsPathRooted(rawName) || rawName.IndexOf(':') >= 0 || rawName.StartsWith("..", StringComparison.Ordinal) || rawName.Contains(".." + Path.DirectorySeparatorChar))
                    {
                        throw new InvalidDataException("安装包内含非法相对路径。");
                    }

                    string outPath = Path.GetFullPath(Path.Combine(destinationDir, rawName));
                    if (!outPath.StartsWith(fullDest, StringComparison.OrdinalIgnoreCase))
                    {
                        throw new InvalidDataException("安装包路径越界检查未通过。");
                    }

                    if (entry.FullName.EndsWith("/", StringComparison.Ordinal) || string.IsNullOrEmpty(entry.Name))
                    {
                        Directory.CreateDirectory(outPath);
                        continue;
                    }

                    string parent = Path.GetDirectoryName(outPath);
                    if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);

                    using (var src = entry.Open())
                    using (var dst = new FileStream(outPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                    {
                        int n;
                        while ((n = src.Read(copyBuf, 0, copyBuf.Length)) > 0)
                        {
                            dst.Write(copyBuf, 0, n);
                            doneBytes += n;
                        }
                    }
                    extractedFiles++;

                    if (reportProgress != null)
                    {
                        int pct = (int)((doneBytes * 100L) / Math.Max(1L, totalBytes));
                        if (pct != lastPct || extractedFiles % 40 == 0)
                        {
                            lastPct = pct;
                            reportProgress(Math.Min(100, pct), entry.Name);
                        }
                    }
                }
            }

            if (extractedFiles < 10)
            {
                throw new InvalidDataException("解压后的程序文件数量异常。");
            }
            return extractedFiles;
        }

        public static CommandResult RunManagedPython(string versionRoot, string modeFlag, int timeoutMs)
        {
            string pythonExe = Path.Combine(versionRoot, "runtime", "python.exe");
            if (!File.Exists(pythonExe))
            {
                throw new FileNotFoundException("解压目录缺少内嵌运行环境 runtime\\python.exe。", pythonExe);
            }

            var psi = new ProcessStartInfo
            {
                FileName = pythonExe,
                Arguments = "-X utf8 -B -m solosub.managed " + modeFlag,
                WorkingDirectory = versionRoot,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8
            };
            psi.EnvironmentVariables["PYTHONUTF8"] = "1";
            psi.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            psi.EnvironmentVariables["OPENBLAS_NUM_THREADS"] = "1";
            psi.EnvironmentVariables["QT_QPA_PLATFORM"] = "offscreen";
            psi.EnvironmentVariables.Remove("SOLOSUB_INSTALL_BASE");
            if (modeFlag == "--activate")
                psi.EnvironmentVariables["SOLOSUB_INSTALL_BASE"] = Path.GetDirectoryName(Path.GetDirectoryName(versionRoot));
            psi.EnvironmentVariables.Remove("PYTHONHOME");
            psi.EnvironmentVariables.Remove("PYTHONPATH");

            var stdout = new StringBuilder();
            var stderr = new StringBuilder();
            using (var proc = new Process { StartInfo = psi })
            using (var outDone = new ManualResetEventSlim(false))
            using (var errDone = new ManualResetEventSlim(false))
            {
                proc.OutputDataReceived += (s, e) =>
                {
                    if (e.Data == null) outDone.Set();
                    else stdout.AppendLine(e.Data);
                };
                proc.ErrorDataReceived += (s, e) =>
                {
                    if (e.Data == null) errDone.Set();
                    else stderr.AppendLine(e.Data);
                };

                if (!proc.Start())
                {
                    throw new InvalidOperationException("无法启动内嵌校验程序。");
                }
                proc.StandardInput.Close();
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();

                bool exited = proc.WaitForExit(timeoutMs);
                if (!exited)
                {
                    try { proc.Kill(); } catch { }
                    return new CommandResult
                    {
                        ExitCode = -1,
                        StdOut = stdout.ToString().Trim(),
                        StdErr = stderr.ToString().Trim(),
                        TimedOut = true
                    };
                }
                outDone.Wait(3000);
                errDone.Wait(3000);
                return new CommandResult
                {
                    ExitCode = proc.ExitCode,
                    StdOut = stdout.ToString().Trim(),
                    StdErr = stderr.ToString().Trim(),
                    TimedOut = false
                };
            }
        }

        // Do not follow links or discard user files placed in a version directory.
        private static bool IsReplaceableTree(string path, string fresh)
        {
            if (IsReparsePoint(path)) return false;
            foreach (string entry in Directory.EnumerateFileSystemEntries(path))
            {
                if (IsReparsePoint(entry)) return false;
                string next = fresh == null ? null : Path.Combine(fresh, Path.GetFileName(entry));
                if (Directory.Exists(entry))
                {
                    if (next != null && !Directory.Exists(next)) return false;
                    if (!IsReplaceableTree(entry, next)) return false;
                }
                else if (next != null && !File.Exists(next)) return false;
            }
            return true;
        }

        private static void TryDeleteDirectory(string path)
        {
            if (string.IsNullOrEmpty(path) || !Directory.Exists(path)) return;
            string leaf = Path.GetFileName(path);
            if (!VersionDirRegex.IsMatch(leaf) &&
                !Regex.IsMatch(leaf, @"^(?:v-[a-f0-9]{12}|\.failed-\d+-[a-f0-9]{8}|\.(?:replace|staging)-\d+\.\d+\.\d+-[a-f0-9]{12}-\d+-[a-f0-9]{8})$"))
                return;
            for (int attempt = 0; attempt < 3; attempt++)
            {
                try
                {
                    if (!IsReplaceableTree(path, null)) return;
                    Directory.Delete(path, true);
                    return;
                }
                catch
                {
                    Thread.Sleep(150);
                }
            }
        }

        // Check only the shared x64 runtime. A missing prerequisite never changes the system.
        public static bool RuntimeReady(string directory)
        {
            try
            {
                Version minimum = new Version(14, 50, 35717, 0);
                foreach (string name in new[] { "vcruntime140.dll", "vcruntime140_1.dll",
                    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll" })
                {
                    string dll = Path.Combine(directory, name);
                    if (!File.Exists(dll)) return false;
                    var info = FileVersionInfo.GetVersionInfo(dll);
                    var found = new Version(info.FileMajorPart, info.FileMinorPart, info.FileBuildPart, info.FilePrivatePart);
                    if (found.CompareTo(minimum) < 0) return false;
                }
                return true;
            }
            catch (Exception) { return false; }
        }

        public const string RuntimeUrl = "https://aka.ms/vc14/vc_redist.x64.exe";
        public const string RuntimeNote = "请先安装或更新 Microsoft Visual C++ v14 运行库（x64），完成后回到这里重试。";

        public static string InstallPerUser(PayloadDescriptor desc, Action<int, string, string> progress)
        {
            return InstallAt(desc, GetUserBaseDir(), progress);
        }

        public static string InstallAt(PayloadDescriptor desc, string directory, Action<int, string, string> progress)
        {
            if (!RuntimeReady(Environment.SystemDirectory))
                throw new InvalidOperationException(RuntimeNote + " " + RuntimeUrl);
            using (var mutex = new Mutex(false, @"Local\solosub.install.current"))
            {
                try {
                    if (!mutex.WaitOne(0))
                        throw new InvalidOperationException("另一个安装程序正在运行，请稍后重试。");
                }
                catch (AbandonedMutexException) { }
                try { return InstallExclusive(desc, NormalizeDirectory(directory), progress); }
                catch (UnauthorizedAccessException) { throw new InvalidOperationException("没有写入权限。请选择你能写入的文件夹。"); }
                catch (PathTooLongException) { throw new InvalidOperationException("安装路径过长。请选择层级更少的文件夹。"); }
                finally { mutex.ReleaseMutex(); }
            }
        }

        private static string InstallExclusive(PayloadDescriptor desc, string baseDir, Action<int, string, string> progress)
        {
            string versionsDir = Path.Combine(baseDir, "versions");
            string targetDir = Path.Combine(versionsDir, desc.VersionDirName);

            progress(2, "检查安装位置", baseDir);
            CheckDirectory(baseDir, desc.Version);
            EnsureNoReparseAncestors(targetDir, baseDir);

            progress(6, "校验安装包完整性", "正在计算内嵌程序包的 SHA-256 摘要…");
            ComputePayloadSha256(desc, pct =>
            {
                int overall = 6 + (pct * 22) / 100;
                progress(overall, "校验安装包完整性", "SHA-256 校验 " + pct + "%");
            });

            Directory.CreateDirectory(versionsDir);
            string stamp = Process.GetCurrentProcess().Id + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
            string stagingDir = Path.Combine(versionsDir, ".staging-" + desc.VersionDirName + "-" + stamp);
            string backupDir = Path.Combine(versionsDir, ".replace-" + desc.VersionDirName + "-" + stamp);
            bool swappedExisting = false;

            try
            {
                progress(28, "正在解压程序文件", "写入独立版本目录 " + desc.VersionDirName);
                ExtractPayloadToDirectory(desc, stagingDir, (pct, name) =>
                {
                    int overall = 28 + (pct * 52) / 100;
                    progress(overall, "正在解压程序文件", "解压 " + pct + "% · " + name);
                });

                progress(82, "准备版本目录", "正在切换到新版本目录…");
                if (Directory.Exists(targetDir))
                {
                    if (!IsReplaceableTree(targetDir, stagingDir))
                        throw new InvalidOperationException("版本目录含有额外文件或链接，已保留。请移出这些文件后重试。");
                    try
                    {
                        Directory.Move(targetDir, backupDir);
                        swappedExisting = true;
                    }
                    catch (IOException)
                    {
                        throw new InvalidOperationException("检测到 solosub 正在运行或文件被占用，请先关闭 solosub 后重试。");
                    }
                    catch (UnauthorizedAccessException)
                    {
                        throw new InvalidOperationException("检测到 solosub 正在运行或目录无写入权限，请先关闭 solosub 后重试。");
                    }
                }

                try
                {
                    Directory.Move(stagingDir, targetDir);
                }
                catch
                {
                    if (swappedExisting && Directory.Exists(backupDir) && !Directory.Exists(targetDir))
                    {
                        try { Directory.Move(backupDir, targetDir); } catch { }
                    }
                    throw;
                }

                try
                {
                    progress(88, "正在检查程序", "检查后自动切换到新版本…");
                    CommandResult res = RunManagedPython(targetDir, "--activate", 120000);
                    if (res.TimedOut)
                        throw new InvalidOperationException("安装检查超时，请关闭占用程序后重试。");
                    if (res.ExitCode != 0)
                    {
                        string detail = !string.IsNullOrWhiteSpace(res.StdOut) ? res.StdOut : res.StdErr;
                        if (string.IsNullOrWhiteSpace(detail)) detail = "离线检查未通过（退出码 " + res.ExitCode + "）。";
                        throw new InvalidOperationException(detail);
                    }
                }
                catch
                {
                    if (swappedExisting && Directory.Exists(backupDir))
                    {
                        try
                        {
                            string failedDir = Path.Combine(versionsDir, ".failed-" + stamp);
                            Directory.Move(targetDir, failedDir);
                            Directory.Move(backupDir, targetDir);
                            TryDeleteDirectory(failedDir);
                        }
                        catch { }
                    }
                    else if (!swappedExisting)
                    {
                        TryDeleteDirectory(targetDir);
                    }
                    throw;
                }

                if (swappedExisting)
                {
                    TryDeleteDirectory(backupDir);
                }

                string launcher = Path.Combine(baseDir, "solosub.exe");
                if (!File.Exists(launcher))
                {
                    throw new InvalidOperationException("版本已校验，但未找到固定启动器 solosub.exe。");
                }

                progress(100, "安装完成", "solosub v" + desc.Version + " 已就绪");
                return launcher;
            }
            finally
            {
                TryDeleteDirectory(stagingDir);
                // A failed first attempt must not leave an empty reserved directory.
                try { Directory.Delete(versionsDir, false); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        private static string JsonEscape(string s)
        {
            if (s == null) return "null";
            var sb = new StringBuilder(s.Length + 8);
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.AppendFormat("\\u{0:x4}", (int)c);
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
            return sb.ToString();
        }

        public static int RunVerifyOnly(string[] args)
        {
            try { Console.OutputEncoding = new UTF8Encoding(false); } catch { }

            string customWorkDir = null;
            string reportPath = null;
            bool keep = false;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--verify-only") continue;
                if ((a == "--work-dir" || a == "--target-dir") && i + 1 < args.Length)
                {
                    customWorkDir = args[++i];
                }
                else if (a == "--report" && i + 1 < args.Length)
                {
                    reportPath = args[++i];
                }
                else if (a == "--keep")
                {
                    keep = true;
                }
            }

            string sandboxBase = null;
            string extractedDir = null;
            string errorMessage = null;
            string payloadSha = "";
            string version = "";
            string versionDirName = "";
            int fileCount = 0;
            CommandResult cmdRes = null;
            bool ok = false;
            var sw = Stopwatch.StartNew();

            try
            {
                PayloadDescriptor desc = InspectSelfPayload();
                version = desc.Version;
                versionDirName = desc.VersionDirName;
                payloadSha = ComputePayloadSha256(desc, null);

                string rootParent = string.IsNullOrWhiteSpace(customWorkDir)
                    ? Path.GetTempPath()
                    : Path.GetFullPath(customWorkDir);
                Directory.CreateDirectory(rootParent);
                string token = "v-" + Guid.NewGuid().ToString("N").Substring(0, 12);
                string proposed = Path.Combine(rootParent, token);
                if (Directory.Exists(proposed) || File.Exists(proposed))
                    throw new InvalidOperationException("临时目录已被占用，请重试。");
                Directory.CreateDirectory(proposed);
                sandboxBase = proposed;
                extractedDir = Path.Combine(sandboxBase, "versions", desc.VersionDirName);

                fileCount = ExtractPayloadToDirectory(desc, extractedDir, null);

                string[] requiredFiles =
                {
                    "solosub.exe",
                    "solosub-bundle.json",
                    "使用指引.txt",
                    "THIRD-PARTY-LICENSES.txt",
                    "LICENSE",
                    "NOTICE.md",
                    "THIRD_PARTY.md",
                    Path.Combine("runtime", "python.exe"),
                    Path.Combine("runtime", "pythonw.exe"),
                    Path.Combine("runtime", "python312._pth"),
                    Path.Combine("tools", "models.json"),
                    Path.Combine("bin", "solosub.zxp"),
                    Path.Combine(".tools", "paired-ctc", "solosub_pair.exe"),
                    Path.Combine(".tools", "paired-ctc", "worker.json"),
                    Path.Combine("solosub", "premiere.pyc"),
                    Path.Combine("solosub", "managed.pyc"),
                    Path.Combine("solosub", "series_terms.json")
                };
                foreach (string rel in requiredFiles)
                {
                    string p = Path.Combine(extractedDir, rel);
                    if (!File.Exists(p))
                    {
                        throw new FileNotFoundException("隔离解压目录缺少必要文件: " + rel, p);
                    }
                }

                cmdRes = RunManagedPython(extractedDir, "--verify", 120000);
                if (cmdRes.TimedOut)
                {
                    throw new InvalidOperationException("solosub.managed --verify 超时。");
                }
                if (cmdRes.ExitCode != 0)
                {
                    throw new InvalidOperationException(
                        "solosub.managed --verify 返回非零退出码 " + cmdRes.ExitCode
                        + (string.IsNullOrWhiteSpace(cmdRes.StdOut) ? "" : " | stdout: " + cmdRes.StdOut)
                        + (string.IsNullOrWhiteSpace(cmdRes.StdErr) ? "" : " | stderr: " + cmdRes.StdErr));
                }

                ok = true;
            }
            catch (Exception ex)
            {
                errorMessage = ex.Message;
                ok = false;
            }
            finally
            {
                sw.Stop();
                if (!keep && !string.IsNullOrEmpty(sandboxBase))
                {
                    TryDeleteDirectory(sandboxBase);
                }
            }

            var json = new StringBuilder();
            json.AppendLine("{");
            json.AppendLine("  \"ok\": " + (ok ? "true" : "false") + ",");
            json.AppendLine("  \"mode\": \"verify-only\",");
            json.AppendLine("  \"version\": " + JsonEscape(version) + ",");
            json.AppendLine("  \"version_dir\": " + JsonEscape(versionDirName) + ",");
            json.AppendLine("  \"payload_sha256\": " + JsonEscape(payloadSha) + ",");
            json.AppendLine("  \"extracted_files\": " + fileCount + ",");
            json.AppendLine("  \"isolated_dir\": " + JsonEscape(extractedDir) + ",");
            json.AppendLine("  \"cleaned_up\": " + ((!keep && !Directory.Exists(sandboxBase ?? "")) ? "true" : "false") + ",");
            json.AppendLine("  \"elapsed_ms\": " + sw.ElapsedMilliseconds + ",");
            json.AppendLine("  \"managed_exit_code\": " + (cmdRes != null ? cmdRes.ExitCode.ToString() : "null") + ",");
            json.AppendLine("  \"managed_stdout\": " + JsonEscape(cmdRes != null ? cmdRes.StdOut : "") + ",");
            json.AppendLine("  \"managed_stderr\": " + JsonEscape(cmdRes != null ? cmdRes.StdErr : "") + ",");
            json.AppendLine("  \"error\": " + JsonEscape(errorMessage));
            json.AppendLine("}");

            if (!string.IsNullOrWhiteSpace(reportPath))
            {
                try
                {
                    string rp = Path.GetFullPath(reportPath);
                    string rdir = Path.GetDirectoryName(rp);
                    if (!string.IsNullOrEmpty(rdir)) Directory.CreateDirectory(rdir);
                    File.WriteAllText(rp, json.ToString(), new UTF8Encoding(false));
                }
                catch { }
            }

            try
            {
                using (var rawOut = Console.OpenStandardOutput())
                using (var writer = new StreamWriter(rawOut, new UTF8Encoding(false)))
                {
                    writer.WriteLine(json.ToString());
                    writer.Flush();
                }
            }
            catch { }

            return ok ? 0 : 1;
        }
    }

    internal sealed class LogoBadge : Control
    {
        public LogoBadge()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw | ControlStyles.UserPaint | ControlStyles.SupportsTransparentBackColor, true);
            BackColor = Color.Transparent;
            Size = new Size(44, 44);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;

            float w = Width - 1f;
            float h = Height - 1f;
            float r = w * 0.275f;

            using (var path = new GraphicsPath())
            {
                path.AddArc(0, 0, r * 2, r * 2, 180, 90);
                path.AddArc(w - r * 2, 0, r * 2, r * 2, 270, 90);
                path.AddArc(w - r * 2, h - r * 2, r * 2, r * 2, 0, 90);
                path.AddArc(0, h - r * 2, r * 2, r * 2, 90, 90);
                path.CloseFigure();

                using (var brush = new LinearGradientBrush(new PointF(0, 0), new PointF(w, h),
                    Color.FromArgb(74, 134, 255), Color.FromArgb(123, 92, 255)))
                {
                    g.FillPath(brush, path);
                }
            }

            float scale = w / 40f;
            float[] heights = { 6.4f, 12f, 16f, 9.6f, 13.6f, 7.2f };
            using (var pen = new Pen(Color.White, 2.8f * scale))
            {
                pen.StartCap = pen.EndCap = LineCap.Round;
                for (int j = 0; j < heights.Length; j++)
                {
                    float x = (8.5f + j * 4.6f) * scale;
                    float half = (heights[j] - 2.8f) / 2;
                    g.DrawLine(pen, x, (15.6f - half) * scale, x, (15.6f + half) * scale);
                }
                g.DrawLine(pen, 10*scale, 28*scale, 30*scale, 28*scale);
                using (var soft = new Pen(Color.FromArgb(160, 255, 255, 255), 2.8f * scale))
                {
                    soft.StartCap = soft.EndCap = LineCap.Round;
                    g.DrawLine(soft, 14*scale, 33*scale, 26*scale, 33*scale);
                }
            }
        }
    }

    internal sealed class RoundedCard : Panel
    {
        public Color FillColor = Color.White;
        public Color BorderColor = Color.FromArgb(218, 225, 239);
        public int CornerRadius = 12;

        public RoundedCard()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw | ControlStyles.UserPaint, true);
            BackColor = Color.FromArgb(245, 247, 251);
        }

        public static GraphicsPath Outline(Rectangle rect, int radius)
        {
            int d = Math.Max(2, Math.Min(radius * 2, Math.Min(rect.Width, rect.Height)));
            var path = new GraphicsPath();
            path.AddArc(rect.X, rect.Y, d, d, 180, 90);
            path.AddArc(rect.Right - d, rect.Y, d, d, 270, 90);
            path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90);
            path.AddArc(rect.X, rect.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            Rectangle rect = new Rectangle(0, 0, Width - 1, Height - 1);
            using (var path = Outline(rect, CornerRadius))
            {
                using (var fill = new SolidBrush(FillColor)) g.FillPath(fill, path);
                using (var pen = new Pen(BorderColor, 1f)) g.DrawPath(pen, path);
            }
        }
    }

    internal sealed class SetupButton : Button
    {
        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            var card = Parent as RoundedCard;
            g.Clear(card != null ? card.FillColor : Parent.BackColor);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            var rect = new Rectangle(0, 0, Width - 1, Height - 1);
            bool hot = Enabled && ClientRectangle.Contains(PointToClient(Cursor.Position));
            bool pressed = hot && Capture && (MouseButtons & MouseButtons.Left) != 0;
            Color fill = hot ? FlatAppearance.MouseOverBackColor : BackColor;
            if (pressed) fill = ControlPaint.Dark(fill, .06f);
            if (!Enabled) fill = ControlPaint.Light(fill, .58f);
            using (var path = RoundedCard.Outline(rect, Height / 4))
            using (var bg = new SolidBrush(fill))
            using (var line = new Pen(FlatAppearance.BorderColor))
            {
                g.FillPath(bg, path);
                g.DrawPath(line, path);
            }
            if (pressed) rect.Offset(0, 1);
            TextRenderer.DrawText(g, Text, Font, rect, Enabled ? ForeColor : Color.FromArgb(104, 119, 151),
                TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.SingleLine);
            if (Focused && ShowFocusCues) ControlPaint.DrawFocusRectangle(g, Rectangle.Inflate(rect, -5, -5));
        }
    }

    internal sealed class SmoothProgressBar : Control
    {
        private int _value;

        public int Value
        {
            get { return _value; }
            set
            {
                int v = Math.Max(0, Math.Min(100, value));
                if (v != _value)
                {
                    _value = v;
                    Invalidate();
                }
            }
        }

        public SmoothProgressBar()
        {
            SetStyle(ControlStyles.AllPaintingInWmPaint | ControlStyles.OptimizedDoubleBuffer | ControlStyles.ResizeRedraw | ControlStyles.UserPaint, true);
            Size = new Size(460, 10);
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            Rectangle full = new Rectangle(0, 0, Width, Height);
            using (var bg = new SolidBrush(Color.FromArgb(226, 233, 246)))
            {
                FillCapsule(g, bg, full);
            }
            if (_value > 0)
            {
                int w = Math.Max(Height, (Width * _value) / 100);
                Rectangle fillRect = new Rectangle(0, 0, Math.Min(Width, w), Height);
                using (var brush = new LinearGradientBrush(full, Color.FromArgb(70, 133, 255), Color.FromArgb(36, 89, 234), LinearGradientMode.Horizontal))
                {
                    FillCapsule(g, brush, fillRect);
                }
            }
        }

        private static void FillCapsule(Graphics g, Brush brush, Rectangle r)
        {
            int d = Math.Min(r.Width, r.Height);
            using (var path = new GraphicsPath())
            {
                path.AddArc(r.X, r.Y, d, d, 180, 90);
                path.AddArc(r.Right - d, r.Y, d, d, 270, 90);
                path.AddArc(r.Right - d, r.Bottom - d, d, d, 0, 90);
                path.AddArc(r.X, r.Bottom - d, d, d, 90, 90);
                path.CloseFigure();
                g.FillPath(brush, path);
            }
        }
    }

    internal sealed class SetupForm : Form
    {
        [DllImport("dwmapi.dll")]
        private static extern int DwmSetWindowAttribute(IntPtr hwnd, int attribute, ref int preference, int size);

        private bool _roundFallback;

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            int round = 2;
            _roundFallback = DwmSetWindowAttribute(Handle, 33, ref round, sizeof(int)) != 0;
            RoundIfNeeded();
        }

        protected override void OnSizeChanged(EventArgs e)
        {
            base.OnSizeChanged(e);
            RoundIfNeeded();
        }

        private void RoundIfNeeded()
        {
            if (!_roundFallback || !IsHandleCreated || WindowState != FormWindowState.Normal) return;
            int d = Math.Max(18, Width / 23);
            using (var outline = new GraphicsPath())
            {
                outline.AddArc(0, 0, d, d, 180, 90);
                outline.AddArc(Width - d, 0, d, d, 270, 90);
                outline.AddArc(Width - d, Height - d, d, d, 0, 90);
                outline.AddArc(0, Height - d, d, d, 90, 90);
                outline.CloseFigure();
                Region = new Region(outline);
            }
        }

        private readonly PayloadDescriptor _desc;
        private readonly string _installBase;
        private bool _busy;
        private bool _waiting;
        internal Func<bool> PremiereRunning = InstallerCore.PremiereActive;
        private readonly string _previousVersion;
        private string _installedLauncher;

        private readonly Label _headline;
        private readonly Label _subtitle;
        private readonly Label _detail;
        private readonly TextBox _pathEntry;
        private readonly RoundedCard _pathBox;
        private readonly Button _browseBtn;
        private readonly SmoothProgressBar _progress;
        private readonly CheckBox _shortcutBox;
        private readonly Button _primaryBtn;
        private readonly Button _secondaryBtn;
        private readonly CheckBox _openAfter;
        private readonly CheckBox _guideAfter;
        private bool _guideChoice = true;
        private readonly Button _closeBtn;

        private enum UiState { Ready, Installing, Done, Failed }
        private UiState _state = UiState.Ready;

        public SetupForm(PayloadDescriptor desc)
        {
            _desc = desc;
            _installBase = InstallerCore.GetUserBaseDir();
            try { _previousVersion = InstallerCore.CheckExistingActiveVersion(_installBase, desc.Version); }
            catch (InvalidOperationException) { /* The normal install path reports a downgrade. */ }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }

            Text = "solosub 安装程序";
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = true;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(245, 247, 251);
            ForeColor = Color.FromArgb(32, 44, 67);
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular, GraphicsUnit.Point);
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(560, 404);
            try
            {
                Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            }
            catch { }

            // Header
            var badge = new LogoBadge { Location = new Point(28, 22), Size = new Size(44, 44) };
            var brand = new Label
            {
                Text = "solosub",
                Location = new Point(84, 21),
                AutoSize = true,
                Font = new Font("Microsoft YaHei UI", 16f, FontStyle.Bold),
                ForeColor = Color.FromArgb(24, 38, 60)
            };
            var meta = new Label
            {
                Text = "Windows x64  ·  v" + _desc.Version,
                Location = new Point(85, 50),
                AutoSize = true,
                Font = new Font("Microsoft YaHei UI", 8.8f),
                ForeColor = Color.FromArgb(95, 110, 134)
            };
            Controls.Add(badge);
            Controls.Add(brand);
            Controls.Add(meta);

            // Main Card
            var card = new RoundedCard
            {
                Location = new Point(28, 84),
                Size = new Size(504, 238)
            };
            Controls.Add(card);

            _headline = new Label
            {
                Text = "安装 solosub",
                Location = new Point(22, 18),
                Size = new Size(460, 28),
                Font = new Font("Microsoft YaHei UI", 12.5f, FontStyle.Bold),
                ForeColor = Color.FromArgb(24, 38, 60),
                BackColor = Color.White
            };
            _subtitle = new Label
            {
                Text = "solosub 是一款开源免费的字幕工具，让你告别手打字幕。\r\n许可为 AGPL-3.0-only。第三方 API 可能收费。",
                Location = new Point(22, 52),
                Size = new Size(460, 43),
                Font = new Font("Microsoft YaHei UI", 9.2f),
                ForeColor = Color.FromArgb(78, 92, 114),
                BackColor = Color.White
            };

            _pathBox = new RoundedCard
            {
                Location = new Point(22, 88),
                Size = new Size(460, 85),
                FillColor = Color.FromArgb(245, 248, 253),
                BorderColor = Color.FromArgb(215, 226, 242),
                CornerRadius = 8
            };
            var pathTitle = new Label
            {
                Text = "安装位置",
                Location = new Point(12, 10),
                Size = new Size(160, 20),
                Font = new Font("Microsoft YaHei UI", 9.3f, FontStyle.Bold),
                ForeColor = Color.FromArgb(38, 54, 77),
                BackColor = _pathBox.FillColor
            };
            var reset = new LinkLabel
            {
                Text = "恢复默认",
                Location = new Point(340, 8),
                Size = new Size(107, 22),
                Font = new Font("Microsoft YaHei UI", 8.8f),
                BackColor = _pathBox.FillColor,
                LinkColor = Color.FromArgb(36, 89, 234),
                LinkBehavior = LinkBehavior.HoverUnderline,
                TextAlign = ContentAlignment.MiddleRight,
                TabIndex = 2
            };
            _pathEntry = new TextBox
            {
                Text = _installBase,
                Location = new Point(8, 7),
                Size = new Size(330, 25),
                Font = new Font("Microsoft YaHei UI", 9.1f),
                AccessibleName = "安装位置",
                BorderStyle = BorderStyle.None,
                ForeColor = Color.FromArgb(46, 61, 86),
                TabIndex = 0
            };
            var input = new RoundedCard {
                Location = new Point(13, 36), Size = new Size(346, 34),
                FillColor = Color.White, BorderColor = Color.FromArgb(197, 211, 232),
                CornerRadius = 5, TabIndex = 0
            };
            input.Controls.Add(_pathEntry);
            input.Click += (s, e) => _pathEntry.Focus();
            _browseBtn = CreateButton("浏览…", false);
            _browseBtn.Location = new Point(367, 36);
            _browseBtn.Size = new Size(80, 34);
            _browseBtn.TabIndex = 1;
            _browseBtn.Click += Browse;
            reset.LinkClicked += (s, e) => PickPath(InstallerCore.DefaultDirectory());
            _pathBox.Controls.Add(pathTitle);
            _pathBox.Controls.Add(input);
            _pathBox.Controls.Add(_browseBtn);
            _pathBox.Controls.Add(reset);

            _progress = new SmoothProgressBar
            {
                Location = new Point(22, 152),
                Size = new Size(460, 10),
                Visible = false
            };

            _detail = new Label
            {
                Text = "程序和本地模型存放在这里。模型可在安装后下载。",
                Location = new Point(22, 186),
                Size = new Size(460, 44),
                AutoEllipsis = true,
                UseMnemonic = false,
                Font = new Font("Microsoft YaHei UI", 8.8f),
                ForeColor = Color.FromArgb(88, 102, 125),
                BackColor = Color.White
            };

            _shortcutBox = new CheckBox
            {
                Text = "创建桌面快捷方式",
                Location = new Point(28, 330),
                Size = new Size(480, 22),
                Checked = true,
                ForeColor = Color.FromArgb(45, 58, 80),
                BackColor = BackColor
            };

            card.Controls.Add(_headline);
            card.Controls.Add(_subtitle);
            card.Controls.Add(_pathBox);
            card.Controls.Add(_progress);
            card.Controls.Add(_detail);
            Controls.Add(_shortcutBox);

            // Bottom action buttons
            _primaryBtn = CreateButton("开始安装", true);
            _primaryBtn.Location = new Point(404, 358);
            _primaryBtn.Size = new Size(128, 34);
            _primaryBtn.Click += OnPrimaryClick;

            _secondaryBtn = CreateButton("创建桌面快捷方式", false);
            _secondaryBtn.Location = new Point(252, 358);
            _secondaryBtn.Size = new Size(142, 34);
            _secondaryBtn.Visible = false;
            _secondaryBtn.Click += OnCreateShortcutClick;

            _openAfter = new CheckBox {
                Text = "打开 solosub",
                Location = new Point(25, 106), Size = new Size(152, 30),
                BackColor = Color.White, ForeColor = Color.FromArgb(35, 48, 72),
                Checked = true, Visible = false, TabIndex = 0
            };
            _guideAfter = new CheckBox {
                Text = "进入使用向导（首次推荐）",
                Location = new Point(192, 106), Size = new Size(286, 30),
                BackColor = Color.White, ForeColor = Color.FromArgb(36, 89, 234),
                Checked = true, Visible = false, TabIndex = 1
            };
            _openAfter.CheckedChanged += (s, e) => {
                _guideAfter.Enabled = _openAfter.Checked;
                _guideAfter.Checked = _openAfter.Checked && _guideChoice;
                RefreshLaunchAction();
            };
            _guideAfter.CheckedChanged += (s, e) => {
                if (_openAfter.Checked) _guideChoice = _guideAfter.Checked;
                RefreshLaunchAction();
            };
            card.Controls.Add(_openAfter);
            card.Controls.Add(_guideAfter);

            _closeBtn = CreateButton("取消", false);
            _closeBtn.Location = new Point(28, 358);
            _closeBtn.Size = new Size(86, 34);
            _closeBtn.Click += (s, e) => Close();
            if (_previousVersion != null)
            {
                bool linked = InstallerCore.ManagedPanelPresent();
                _headline.Text = "更新 SoloSub   v" + _previousVersion + "  →  v" + _desc.Version;
                _subtitle.Text = linked
                    ? "PR 插件将一起更新。\r\n保存工程并退出 PR 后，安装会自动继续。"
                    : "沿用原安装目录、模型和设置。\r\n未启用的 PR 插件会保持关闭。";
                _primaryBtn.Text = "一键更新";
                _shortcutBox.Checked = false;
                _guideChoice = false;
                _guideAfter.Checked = false;
                _detail.Text = "沿用当前目录即可，无需卸载旧版。";
            }

            Controls.Add(_primaryBtn);
            Controls.Add(_secondaryBtn);
            Controls.Add(_closeBtn);

            _pathEntry.TextChanged += (s, e) => {
                if (_busy) return;
                _detail.ForeColor = Color.FromArgb(88, 102, 125);
                _detail.Text = !string.Equals(_installBase, _pathEntry.Text, StringComparison.OrdinalIgnoreCase)
                    && File.Exists(Path.Combine(_installBase, "current.txt"))
                    ? "旧目录的模型和字幕将保留。可在向导中导入原来的模型。"
                    : "程序和本地模型存放在这里。模型可在安装后下载。";
            };
            AcceptButton = _primaryBtn;
            ActiveControl = _primaryBtn;
        }

        private void PickPath(string path)
        {
            _pathEntry.Text = path;
            _pathEntry.SelectionStart = path.Length;
            _pathEntry.ScrollToCaret();
            _pathEntry.Focus();
        }

        private void Browse(object sender, EventArgs e)
        {
            using (var dialog = new FolderBrowserDialog())
            {
                dialog.Description = "选择安装位置。已有其他文件时，会新建 solosub 子文件夹。";
                dialog.ShowNewFolderButton = true;
                string start = _pathEntry.Text.Trim();
                if (!Directory.Exists(start)) start = _installBase;
                while (!string.IsNullOrEmpty(start) && !Directory.Exists(start))
                    start = Path.GetDirectoryName(start);
                if (!string.IsNullOrEmpty(start)) dialog.SelectedPath = start;
                if (dialog.ShowDialog(this) != DialogResult.OK) return;
                try { PickPath(InstallerCore.PickedDirectory(dialog.SelectedPath)); }
                catch (Exception)
                {
                    _detail.ForeColor = Color.FromArgb(165, 51, 24);
                    _detail.Text = "无法使用这个位置，请另选一个可写入的文件夹。";
                }
            }
        }

        private static Button CreateButton(string text, bool primary)
        {
            var btn = new SetupButton
            {
                Text = text,
                FlatStyle = FlatStyle.Flat,
                Cursor = Cursors.Hand,
                Font = new Font("Microsoft YaHei UI", 9.2f, primary ? FontStyle.Bold : FontStyle.Regular)
            };
            if (primary)
            {
                btn.BackColor = Color.FromArgb(36, 89, 234);
                btn.ForeColor = Color.White;
                btn.FlatAppearance.BorderColor = Color.FromArgb(36, 89, 234);
                btn.FlatAppearance.MouseOverBackColor = Color.FromArgb(47, 102, 242);
            }
            else
            {
                btn.BackColor = Color.White;
                btn.ForeColor = Color.FromArgb(35, 48, 72);
                btn.FlatAppearance.BorderColor = Color.FromArgb(207, 217, 232);
                btn.FlatAppearance.MouseOverBackColor = Color.FromArgb(240, 245, 255);
            }
            btn.FlatAppearance.BorderSize = 1;
            return btn;
        }

        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (_busy)
            {
                e.Cancel = true;
                return;
            }
            base.OnFormClosing(e);
        }

        private async void OnPrimaryClick(object sender, EventArgs e)
        {
            if (_state == UiState.Done)
            {
                string argument = LaunchArgument();
                if (argument == null) Close();
                else LaunchApp(argument);
                return;
            }
            await StartInstallAsync();
        }

        private void OnCreateShortcutClick(object sender, EventArgs e)
        {
            if (string.IsNullOrEmpty(_installedLauncher)) return;
            try
            {
                NativeShortcut.CreateDesktopShortcut(_installedLauncher);
                _secondaryBtn.Text = "已创建桌面快捷方式";
                _secondaryBtn.Enabled = false;
                _detail.ForeColor = Color.FromArgb(0, 119, 96);
                _detail.Text = "已在桌面创建 solosub 快捷方式，指向固定启动器。";
            }
            catch (Exception ex)
            {
                _detail.ForeColor = Color.FromArgb(165, 51, 24);
                _detail.Text = "创建桌面快捷方式失败：" + ex.Message;
            }
        }

        internal string LaunchArgument()
        {
            if (!_openAfter.Checked) return null;
            return _guideAfter.Checked ? "--guide" : "--workbench";
        }

        private void RefreshLaunchAction()
        {
            if (_state != UiState.Done) return;
            _primaryBtn.Text = !_openAfter.Checked ? "完成" :
                _guideAfter.Checked ? "打开使用向导" : "打开工作台";
        }

        internal void ShowCompletion(bool shortcutDone, string shortcutNote)
        {
            _state = UiState.Done;
            _busy = false;
            _pathBox.Visible = false;
            _progress.Visible = true;
            _progress.Value = 100;
            _headline.Text = "solosub v" + _desc.Version + (_previousVersion == null ? " 安装完成" : " 更新完成");
            _subtitle.Text = _previousVersion == null
                ? "第一次使用，建议跟着向导测试密钥、下载本地模型。"
                : InstallerCore.ManagedPanelPresent()
                  ? "PR 插件已同步，重新打开 Premiere Pro 即可使用。"
                  : "更新完成，原有设置已保留。";
            _detail.ForeColor = Color.FromArgb(78, 92, 114);
            _detail.Text = (string.IsNullOrEmpty(shortcutNote) ? "" : shortcutNote + "  ")
                + "在工作台按 F1，随时可以重新打开向导。";
            _shortcutBox.Visible = false;
            _openAfter.Visible = true;
            _guideAfter.Visible = true;
            _primaryBtn.Enabled = true;
            _secondaryBtn.Visible = !shortcutDone;
            _secondaryBtn.Enabled = !shortcutDone;
            _closeBtn.Enabled = true;
            _closeBtn.Text = "关闭";
            RefreshLaunchAction();
            ActiveControl = _primaryBtn;
        }

        private void LaunchApp(string arguments)
        {
            if (string.IsNullOrEmpty(_installedLauncher) || !File.Exists(_installedLauncher)) return;
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = _installedLauncher,
                    Arguments = arguments ?? "",
                    WorkingDirectory = Path.GetDirectoryName(_installedLauncher),
                    UseShellExecute = true
                };
                Process.Start(psi);
                Close();
            }
            catch (Exception ex)
            {
                _detail.ForeColor = Color.FromArgb(165, 51, 24);
                _detail.Text = "无法启动 solosub：" + ex.Message;
            }
        }

        private async Task StartInstallAsync()
        {
            if (_busy || _waiting) return;
            string folder;
            try
            {
                folder = InstallerCore.NormalizeDirectory(_pathEntry.Text);
                _pathEntry.Text = folder;
            }
            catch (Exception ex)
            {
                _detail.ForeColor = Color.FromArgb(165, 51, 24);
                _detail.Text = ex.Message;
                _pathEntry.Focus();
                return;
            }
            if (!InstallerCore.RuntimeReady(Environment.SystemDirectory))
            {
                _detail.ForeColor = Color.FromArgb(165, 51, 24);
                _detail.Text = InstallerCore.RuntimeNote;
                _primaryBtn.Text = "重新检查";
                if (MessageBox.Show(this, InstallerCore.RuntimeNote + "\r\n\r\n现在打开微软官方下载链接吗？",
                    "需要安装运行库", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
                {
                    try { Process.Start(new ProcessStartInfo(InstallerCore.RuntimeUrl) { UseShellExecute = true }); }
                    catch (Exception) { _detail.Text = "下载地址  " + InstallerCore.RuntimeUrl; }
                }
                return;
            }
            if (InstallerCore.ManagedPanelPresent())
            {
                // Keep Cancel and the window close button live until installation actually starts.
                _waiting = true;
                _primaryBtn.Enabled = false;
                _pathBox.Enabled = false;
                try
                {
                    while (PremiereRunning())
                    {
                        _headline.Text = "等待 Premiere Pro 退出";
                        _subtitle.Text = "请先保存工程，再退出 PR。\r\n保持此窗口打开，更新会自动继续。";
                        _detail.Text = "尚未修改已安装的程序，可以随时取消。";
                        _primaryBtn.Text = "等待中…";
                        await Task.Delay(1200);
                        if (IsDisposed || Disposing || !IsHandleCreated) return;
                    }
                }
                catch (Exception)
                {
                    _detail.Text = "无法确认 PR 是否已退出。请保存工程，退出 PR 后重试。";
                    _primaryBtn.Text = "重新检查";
                    return;
                }
                finally
                {
                    _waiting = false;
                    if (!IsDisposed && !Disposing)
                    {
                        _primaryBtn.Enabled = true;
                        _pathBox.Enabled = true;
                    }
                }
            }
            _busy = true;
            _state = UiState.Installing;

            _pathBox.Visible = false;
            _progress.Visible = true;
            _progress.Value = 2;
            _shortcutBox.Enabled = false;
            _primaryBtn.Enabled = false;
            _primaryBtn.Text = "正在安装…";
            _secondaryBtn.Visible = false;
            _closeBtn.Enabled = false;
            _headline.Text = "正在安装 solosub v" + _desc.Version;
            _subtitle.Text = "正在安装到  " + folder;
            _detail.ForeColor = Color.FromArgb(78, 92, 114);
            _detail.Text = "正在初始化…";

            bool createShortcut = _shortcutBox.Checked;

            try
            {
                string launcher = await Task.Run(() =>
                    InstallerCore.InstallAt(_desc, folder, (pct, title, msg) =>
                    {
                        if (IsDisposed || !IsHandleCreated) return;
                        BeginInvoke(new Action(() =>
                        {
                            _progress.Value = pct;
                            _headline.Text = title;
                            _detail.Text = msg;
                        }));
                    }));

                _installedLauncher = launcher;
                bool shortcutDone = false;
                string shortcutNote = "";
                if (createShortcut)
                {
                    try
                    {
                        NativeShortcut.CreateDesktopShortcut(launcher);
                        shortcutDone = true;
                        shortcutNote = "已创建桌面快捷方式。";
                    }
                    catch (Exception sx)
                    {
                        shortcutNote = "未能自动创建桌面快捷方式（" + sx.Message + "），可稍后手动创建。";
                    }
                }

                ShowCompletion(shortcutDone, shortcutNote);
            }
            catch (Exception ex)
            {
                _state = UiState.Failed;
                _busy = false;
                _pathBox.Visible = true;
                _progress.Visible = false;
                _headline.Text = "安装未能完成";
                _subtitle.Text = "请根据下方提示处理后重试。";
                _detail.ForeColor = Color.FromArgb(165, 51, 24);
                _detail.Text = ex.Message;

                _shortcutBox.Enabled = true;
                _primaryBtn.Enabled = true;
                _primaryBtn.Text = "重新尝试";
                _closeBtn.Enabled = true;
                _closeBtn.Text = "关闭";
            }
        }
    }

    internal static class Program
    {
        private static void EnableLongPaths()
        {
            try
            {
                Type appCtx = typeof(object).Assembly.GetType("System.AppContext");
                if (appCtx != null)
                {
                    MethodInfo setSwitch = appCtx.GetMethod("SetSwitch", new[] { typeof(string), typeof(bool) });
                    if (setSwitch != null)
                    {
                        setSwitch.Invoke(null, new object[] { "Switch.System.IO.UseLegacyPathHandling", false });
                        setSwitch.Invoke(null, new object[] { "Switch.System.IO.BlockLongPaths", false });
                    }
                }
            }
            catch { }
        }

        [STAThread]
        private static int Main(string[] args)
        {
            EnableLongPaths();
            if (args != null)
            {
                foreach (string arg in args)
                {
                    if (string.Equals(arg, "--verify-only", StringComparison.OrdinalIgnoreCase))
                    {
                        return InstallerCore.RunVerifyOnly(args);
                    }
                }
            }

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            try
            {
                PayloadDescriptor desc = InstallerCore.InspectSelfPayload();
                using (var form = new SetupForm(desc))
                {
                    Application.Run(form);
                }
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    ex.Message,
                    "solosub 安装程序",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning);
                return 1;
            }
        }
    }
}
