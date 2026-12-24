// 時地人 WWW 安裝程式。以 Windows 內建的 csc.exe（C# 5）編譯，見 tools/build_installer.py
// 靜默安裝：時地人安裝檔.exe /silent /dir=D:\WWW /port=8088 /remote=0 /log=D:\setup.log
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

class Options {
    public string Dir; public int Port = 8088; public bool Remote, Desktop = true, Autostart = true, Silent, Fresh = true;
    public List<Dep> Install = new List<Dep>();
}

/// 一個需要（或建議）安裝的程式
class Dep {
    public string Name, Why, WingetId, Url, Found; public bool Required; public Func<string> Find;
    public void Check() { try { Found = Find(); } catch { Found = null; } }
}

static class Sys {
    public static string Env(string n) { return Environment.GetEnvironmentVariable(n) ?? ""; }
    public static string LocalApp { get { return Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData); } }
    public static string ProgramFiles { get { return Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles); } }

    public static string Winget() { return First(Path.Combine(LocalApp, @"Microsoft\WindowsApps\winget.exe")); }
    static string First(params string[] c) { foreach (var p in c) if (File.Exists(p)) return p; return null; }

    /// 目前程式啟動之後才安裝的東西不在自己的 PATH 裡，所以每次都重讀登錄檔
    public static IEnumerable<string> PathDirs() {
        var all = Env("PATH") + ";" + Registry.GetValue(@"HKEY_CURRENT_USER\Environment", "Path", "") + ";" +
                  Registry.GetValue(@"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "Path", "");
        foreach (var d in all.Split(';')) if (d.Trim().Length > 2) yield return Environment.ExpandEnvironmentVariables(d.Trim().Trim('"'));
    }
    public static string OnPath(string exe) {
        foreach (var d in PathDirs()) { try { var p = Path.Combine(d, exe); if (File.Exists(p)) return p; } catch (ArgumentException) { } }
        return null;
    }

    public static string Ask(string exe, string args) {
        try {
            var si = new ProcessStartInfo(exe, args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
            using (var p = Process.Start(si)) {
                p.ErrorDataReceived += delegate { }; p.BeginErrorReadLine();
                var o = p.StandardOutput.ReadToEnd();
                if (!p.WaitForExit(15000)) { p.Kill(); return null; }
                return p.ExitCode == 0 ? o.Trim() : null;
            }
        } catch { return null; }
    }

    public static string Python() {
        var cands = new List<string>();
        var py = First(Path.Combine(Env("WINDIR"), "py.exe"), Path.Combine(LocalApp, @"Programs\Python\Launcher\py.exe"));
        foreach (var v in new[] { "10", "11", "12" }) {
            if (py != null) { var r = Ask(py, "-3." + v + " -c \"import sys;print(sys.executable)\""); if (!string.IsNullOrEmpty(r)) cands.Add(r); }
            cands.Add(Path.Combine(LocalApp, @"Programs\Python\Python3" + v + @"\python.exe"));
            cands.Add(Path.Combine(ProgramFiles, "Python3" + v + @"\python.exe"));
            cands.Add(@"C:\Python3" + v + @"\python.exe");
        }
        foreach (var c in cands) {
            if (!File.Exists(c)) continue;
            var r = Ask(c, "-c \"import sys,struct,venv,ensurepip;print(sys.version_info[1],struct.calcsize('P')*8)\"");
            if (r == "10 64" || r == "11 64" || r == "12 64") return c;
        }
        return null;
    }

    public static string VcRuntime() {
        var s = Path.Combine(Env("WINDIR"), "System32");
        foreach (var f in new[] { "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll" }) if (!File.Exists(Path.Combine(s, f))) return null;
        var v = FileVersionInfo.GetVersionInfo(Path.Combine(s, "msvcp140.dll"));
        return v.FileMajorPart > 14 || v.FileMajorPart == 14 && v.FileMinorPart >= 30 ? v.FileVersion : null;
    }

    public static string Ffmpeg() {
        var p = OnPath("ffmpeg.exe");
        if (p != null && OnPath("ffprobe.exe") != null) return p;
        var root = Path.Combine(LocalApp, @"Microsoft\WinGet\Packages");
        if (Directory.Exists(root))
            foreach (var d in Directory.GetDirectories(root, "Gyan.FFmpeg*"))
                foreach (var x in Directory.GetDirectories(d)) { var f = Path.Combine(x, @"bin\ffmpeg.exe"); if (File.Exists(f)) return f; }
        return First(Path.Combine(ProgramFiles, @"ffmpeg\bin\ffmpeg.exe"), @"C:\ffmpeg\bin\ffmpeg.exe");
    }

    public static string Tailscale() { return OnPath("tailscale.exe") ?? First(Path.Combine(ProgramFiles, @"Tailscale\tailscale.exe")); }

    public static bool PortFree(int port) {
        try { var l = new TcpListener(IPAddress.Loopback, port) { ExclusiveAddressUse = true }; l.Start(); l.Stop(); return true; } catch (SocketException) { return false; }
    }
    public static int FreePort(int from) { for (var p = from; p < Math.Min(65535, from + 200); p++) if (PortFree(p)) return p; return from; }

    public static bool Installed(string dir) { return File.Exists(Path.Combine(dir, @"www\__init__.py")) && File.Exists(Path.Combine(dir, "app.pyw")); }
    public static int PortOf(string dir) {
        try { var m = Regex.Match(File.ReadAllText(Path.Combine(dir, @"data\config.json")), "\"port\"\\s*:\\s*(\\d+)"); return m.Success ? int.Parse(m.Groups[1].Value) : Installed(dir) ? 8088 : 0; } catch { return Installed(dir) ? 8088 : 0; }
    }
    public static void Open(string url) { try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); } catch (Exception e) { MessageBox.Show(url + "\n\n" + e.Message, "無法打開"); } }

    public static List<Dep> Deps() {
        return new List<Dep> {
            new Dep { Name = "Python 3.10", Why = "執行本程式（3.10 到 3.12 都可以）", WingetId = "Python.Python.3.10", Url = "https://www.python.org/downloads/release/python-31011/", Required = true, Find = Python },
            new Dep { Name = "Microsoft Visual C++ 執行元件", Why = "人臉辨識需要；安裝時 Windows 會問是否允許變更", WingetId = "Microsoft.VCRedist.2015+.x64", Url = "https://aka.ms/vs/17/release/vc_redist.x64.exe", Required = true, Find = VcRuntime },
            new Dep { Name = "FFmpeg", Why = "影片的縮圖、拍攝時間與播放（沒有的話影片功能不完整）", WingetId = "Gyan.FFmpeg", Url = "https://www.gyan.dev/ffmpeg/builds/", Find = Ffmpeg } };
    }
    public static Dep TailscaleDep() {
        return new Dep { Name = "Tailscale", Why = "從外面用手機連回這台電腦", WingetId = "Tailscale.Tailscale", Url = "https://tailscale.com/download/windows", Find = Tailscale };
    }
}

/// 實際的安裝步驟（視窗與靜默模式共用）
class Installer {
    readonly Options o; readonly Action<string> log; readonly Action<int, string> step;
    public readonly List<string> Warnings = new List<string>();
    public Installer(Options o, Action<string> log, Action<int, string> step) { this.o = o; this.log = log; this.step = step; }
    string P(string rel) { return Path.Combine(o.Dir, rel); }

    int Run(string exe, string args, string cwd = null) {
        var si = new ProcessStartInfo(exe, args) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = cwd ?? Path.GetTempPath() };
        si.EnvironmentVariables["PYTHONUTF8"] = "1"; si.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
        si.EnvironmentVariables["PIP_DISABLE_PIP_VERSION_CHECK"] = "1";
        si.EnvironmentVariables.Remove("PYTHONHOME"); si.EnvironmentVariables.Remove("PYTHONPATH"); si.EnvironmentVariables.Remove("WWW_PORT");
        using (var p = new Process { StartInfo = si }) {
            DataReceivedEventHandler h = (s, e) => { var t = (e.Data ?? "").Trim(); if (t.Length > 1 && !Regex.IsMatch(t, @"^[\s\-\\|/█▒.%\d KMGB]+$")) log("    " + t); };
            p.OutputDataReceived += h; p.ErrorDataReceived += h;
            p.Start(); p.BeginOutputReadLine(); p.BeginErrorReadLine(); p.WaitForExit();
            return p.ExitCode;
        }
    }

    public void Go() {
        o.Dir = Path.GetFullPath(o.Dir);
        if (Directory.Exists(P(".git"))) throw new Exception("這個資料夾是程式的原始資料夾，不能把安裝檔裝在上面。請選別的資料夾。");
        o.Fresh = !Sys.Installed(o.Dir);

        step(3, "準備安裝"); StopRunning();
        var n = 0;
        foreach (var d in o.Install) {
            step(5 + 20 * n++ / Math.Max(1, o.Install.Count), "安裝 " + d.Name + "（可能要幾分鐘，Windows 詢問時請按「是」）");
            var w = Sys.Winget();
            if (w == null) { Fail(d, "這台電腦沒有 winget"); continue; }
            var code = Run(w, "install --id " + d.WingetId + " -e --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity");
            d.Check();
            if (d.Found == null) Fail(d, "安裝沒有成功，代碼 " + code); else log("✓ " + d.Name);
        }
        var py = Sys.Python();
        if (py == null) throw new Exception("找不到可用的 Python（需要 64 位元的 3.10、3.11 或 3.12）。請先安裝 Python 再試一次。");
        if (Sys.VcRuntime() == null) Warnings.Add("缺少 Microsoft Visual C++ 執行元件，人臉辨識可能無法使用。");

        step(27, "複製程式"); Extract();
        step(32, "建立執行環境");
        var vpy = P(@".venv\Scripts\python.exe");
        if (!File.Exists(vpy) || Sys.Ask(vpy, "-c \"print(1)\"") != "1")
            if (Run(py, "-m venv --clear \"" + P(".venv") + "\"") != 0) throw new Exception("建立執行環境失敗。");
        step(38, "下載並安裝需要的元件（約 200 MB）");
        if (Run(vpy, "-m pip install --no-input --progress-bar off -r \"" + P("requirements.txt") + "\"") != 0)
            throw new Exception("安裝元件失敗，請確認網路正常後按「重試」。");
        if (Run(vpy, "-c \"import cv2, onnxruntime, numpy, rawpy, pillow_heif, fastapi, uvicorn, pystray\"") != 0)
            Warnings.Add("有元件無法載入，人臉辨識可能無法使用。多半是缺少 Microsoft Visual C++ 執行元件，安裝後再執行一次本安裝檔。");
        step(70, "下載人臉模型與地名資料（約 300 MB，只需一次）");
        if (Run(vpy, "\"" + P(@"tools\setup_assets.py") + "\"", o.Dir) != 0) Warnings.Add("有模型或地名資料沒有下載成功，之後再執行一次本安裝檔就會補上。");
        step(95, "儲存設定");
        if (Run(vpy, "\"" + P(@"tools\configure.py") + "\" --port " + o.Port + " --remote " + (o.Remote ? 1 : 0) +
                (o.Silent ? "" : " --desktop " + (o.Desktop ? 1 : 0) + " --autostart " + (o.Autostart ? 1 : 0)), o.Dir) != 0) throw new Exception("儲存設定失敗。");
        if (!o.Silent) Registry.SetValue(@"HKEY_CURRENT_USER\Software\ShiDiRenWWW", "Dir", o.Dir);
        step(100, "安裝完成");
    }

    void Fail(Dep d, string why) { log("✗ " + d.Name + "：" + why); if (!d.Required) Warnings.Add(d.Name + " 沒有安裝成功（" + why + "）。可以到 " + d.Url + " 自己下載安裝。"); }

    /// 更新時先請正在執行的程式結束
    void StopRunning() {
        if (o.Fresh) return;
        var port = Sys.PortOf(o.Dir);
        if (port == 0 || Sys.PortFree(port)) return;
        try {
            var r = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/quit"); r.Method = "POST"; r.ContentLength = 0; r.Timeout = 8000; r.Proxy = null;
            r.GetResponse().Close();
        } catch (WebException e) {
            var h = e.Response as HttpWebResponse;
            if (h != null && (int)h.StatusCode == 409) throw new Exception("時地人正在整理資料夾或同步備份，請等它完成再更新。");
        }
        log("等待時地人結束…");
        for (var i = 0; i < 60; i++) { if (Sys.PortFree(port)) { Thread.Sleep(2000); return; } Thread.Sleep(1000); }
        throw new Exception("時地人還在執行。請在右下角系統匣的圖示按右鍵選「結束 WWW」，再按「重試」。");
    }

    void Extract() {
        Directory.CreateDirectory(o.Dir);
        var root = Path.GetFullPath(o.Dir).TrimEnd('\\') + "\\";
        using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using (var z = new ZipArchive(s, ZipArchiveMode.Read)) {
            foreach (var e in z.Entries) {
                var to = Path.GetFullPath(Path.Combine(root, e.FullName));
                if (!to.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("安裝檔內容有誤");
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                using (var a = e.Open()) using (var b = File.Create(to)) a.CopyTo(b);
            }
            log("    " + z.Entries.Count + " 個檔案");
        }
    }
}

class Wizard : Form {
    static readonly Color Navy = Color.FromArgb(18, 28, 63), Blue = Color.FromArgb(37, 99, 235), Grey = Color.FromArgb(90, 100, 125), Green = Color.FromArgb(21, 128, 58), Red = Color.FromArgb(200, 40, 40);
    readonly Panel[] pages = new Panel[4];
    readonly string[] titles = { "安裝位置與埠號", "需要的程式", "要不要從外面用手機看？", "安裝" };
    int at; bool busy, done;
    readonly Label title = new Label(), stepNo = new Label();
    readonly Button back = new Button(), next = new Button(), cancel = new Button();
    readonly TextBox dir = new TextBox(); readonly NumericUpDown port = new NumericUpDown(); readonly Label portNote = new Label(), dirNote = new Label();
    readonly CheckBox desktop = new CheckBox(), autostart = new CheckBox(), openNow = new CheckBox();
    readonly List<Dep> deps = Sys.Deps(); readonly List<Row> rows = new List<Row>(); readonly Dep ts = Sys.TailscaleDep(); Row tsRow;
    readonly RadioButton rNo = new RadioButton(), rYes = new RadioButton(); readonly Panel tsBox = new Panel();
    readonly ProgressBar bar = new ProgressBar(); readonly Label now = new Label(), result = new Label(); readonly TextBox logBox = new TextBox();
    readonly Label checking = new Label();

    class Row { public Dep D; public Label State; public CheckBox Auto; public LinkLabel Link; }

    public Wizard() {
        SuspendLayout();
        AutoScaleDimensions = new SizeF(96, 96); AutoScaleMode = AutoScaleMode.Dpi;
        Font = new Font("Microsoft JhengHei UI", 10f); Text = "時地人 WWW 安裝程式 " + Build.Version; ClientSize = new Size(720, 560);
        FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; StartPosition = FormStartPosition.CenterScreen; BackColor = Color.White;
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);

        var head = new Panel { Bounds = new Rectangle(0, 0, 720, 76), BackColor = Navy };
        var pic = new PictureBox { Bounds = new Rectangle(20, 14, 48, 48), SizeMode = PictureBoxSizeMode.Zoom, Image = Image.FromStream(Assembly.GetExecutingAssembly().GetManifestResourceStream("icon.png")) };
        title.SetBounds(82, 12, 610, 32); title.ForeColor = Color.White; title.Font = new Font("Microsoft JhengHei UI", 15f, FontStyle.Bold);
        stepNo.SetBounds(84, 46, 600, 20); stepNo.ForeColor = Color.FromArgb(170, 185, 225); stepNo.Font = new Font("Microsoft JhengHei UI", 9f);
        head.Controls.AddRange(new Control[] { pic, title, stepNo }); Controls.Add(head);
        for (var i = 0; i < 4; i++) { pages[i] = new Panel { Bounds = new Rectangle(0, 76, 720, 420), Visible = false }; Controls.Add(pages[i]); }
        var foot = new Panel { Bounds = new Rectangle(0, 496, 720, 64), BackColor = Color.FromArgb(244, 246, 251) };
        Btn(cancel, "取消", 24, Color.White, Navy); Btn(back, "上一步", 440, Color.White, Navy); Btn(next, "下一步", 570, Blue, Color.White);
        foot.Controls.AddRange(new Control[] { cancel, back, next }); Controls.Add(foot);
        cancel.Click += delegate { Close(); }; back.Click += delegate { Show(at - 1); }; next.Click += delegate { Next(); };

        PageWhere(); PageDeps(); PageRemote(); PageRun();
        ResumeLayout(false); PerformLayout();
        FormClosing += (s, e) => { if (busy && MessageBox.Show(this, "正在安裝，確定要中止嗎？之後可以再執行一次安裝檔接著裝。", Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) e.Cancel = true; else if (done && openNow.Checked) Launch(); };
        Show(0);
    }

    static void Btn(Button b, string t, int x, Color bg, Color fg) { b.Text = t; b.SetBounds(x, 14, 124, 36); b.FlatStyle = FlatStyle.Flat; b.BackColor = bg; b.ForeColor = fg; b.FlatAppearance.BorderColor = Color.FromArgb(205, 212, 228); }
    static Label Text_(Control p, string t, int y, int h, Color? c = null, float size = 10f, bool bold = false, int x = 28, int w = 664) {
        var l = new Label { Text = t, ForeColor = c ?? Navy, Font = new Font("Microsoft JhengHei UI", size, bold ? FontStyle.Bold : FontStyle.Regular) }; l.SetBounds(x, y, w, h); p.Controls.Add(l); return l;
    }
    static LinkLabel Link(Control p, string t, string url, int x, int y, int w) { var l = new LinkLabel { Text = t, LinkColor = Blue }; l.SetBounds(x, y, w, 24); l.LinkClicked += delegate { Sys.Open(url); }; p.Controls.Add(l); return l; }

    void PageWhere() {
        var p = pages[0];
        Text_(p, "安裝到哪個資料夾", 22, 24, null, 10.5f, true);
        dir.SetBounds(30, 50, 540, 28); p.Controls.Add(dir);
        var b = new Button { Text = "瀏覽…" }; b.SetBounds(582, 48, 108, 32); p.Controls.Add(b);
        b.Click += delegate { using (var d = new FolderBrowserDialog { Description = "選擇安裝位置", SelectedPath = Directory.Exists(dir.Text) ? dir.Text : "" }) if (d.ShowDialog(this) == DialogResult.OK) dir.Text = Directory.GetFileSystemEntries(d.SelectedPath).Length == 0 || Sys.Installed(d.SelectedPath) ? d.SelectedPath : Path.Combine(d.SelectedPath, "ShiDiRenWWW"); };
        dirNote.SetBounds(28, 84, 664, 44); dirNote.ForeColor = Grey; p.Controls.Add(dirNote);
        Text_(p, "埠號（網址最後面的數字）", 142, 24, null, 10.5f, true);
        port.Minimum = 1024; port.Maximum = 65535; port.SetBounds(30, 170, 110, 28); p.Controls.Add(port);
        portNote.SetBounds(154, 173, 530, 24); p.Controls.Add(portNote);
        Text_(p, "不確定就用預設的 8088。這台電腦有別的程式用到同一個埠號時才需要換，裝好後也能在「設定」更改。", 204, 44, Grey);
        desktop.Text = "在桌面建立捷徑"; desktop.Checked = true; desktop.SetBounds(30, 268, 400, 28); p.Controls.Add(desktop);
        autostart.Text = "登入 Windows 後自動在背景執行（要從手機看照片時建議打開）"; autostart.Checked = true; autostart.SetBounds(30, 300, 640, 28); p.Controls.Add(autostart);
        var old = Registry.GetValue(@"HKEY_CURRENT_USER\Software\ShiDiRenWWW", "Dir", null) as string;
        dir.TextChanged += delegate { DirChanged(); }; port.ValueChanged += delegate { PortChanged(); };
        port.Value = Sys.FreePort(8088);
        dir.Text = old != null && Sys.Installed(old) ? old : Path.Combine(Sys.LocalApp, @"Programs\ShiDiRenWWW");
        PortChanged();
    }
    bool Update_() { try { return Sys.Installed(dir.Text); } catch { return false; } }
    void DirChanged() {
        if (Update_()) { dirNote.ForeColor = Green; dirNote.Text = "這裡已經裝過，會更新成 " + Build.Version + " 版。照片索引、人名和設定都會保留。"; var n = Sys.PortOf(dir.Text); if (n >= 1024) port.Value = n; }
        else { dirNote.ForeColor = Grey; dirNote.Text = "需要約 1.5 GB，之後縮圖會再用到一些空間。你的照片不會被搬動。"; }
    }
    bool PortOk() { var n = (int)port.Value; return Sys.PortFree(n) || Update_() && Sys.PortOf(dir.Text) == n; }
    void PortChanged() {
        var ok = PortOk(); portNote.ForeColor = ok ? Green : Red;
        portNote.Text = ok ? "✓ 可以使用，網址會是 http://127.0.0.1:" + port.Value : "✗ 已被其他程式使用，可以改用 " + Sys.FreePort((int)port.Value + 1);
    }

    Row AddRow(Control p, Dep d, int y) {
        var r = new Row { D = d };
        Text_(p, d.Name + (d.Required ? "" : "（建議）"), y, 24, null, 10.5f, true, 28, 400);
        Text_(p, d.Why, y + 25, 22, Grey, 9.5f, false, 28, 420);
        r.State = Text_(p, "", y, 24, null, 10f, true, 450, 240);
        r.Auto = new CheckBox { Text = "自動安裝", Checked = true, Visible = false }; r.Auto.SetBounds(450, y + 24, 100, 24); p.Controls.Add(r.Auto);
        r.Link = Link(p, "自己下載", d.Url, 560, y + 26, 120); r.Link.Visible = false;
        return r;
    }
    void Paint_(Row r) {
        var ok = r.D.Found != null; r.State.Text = ok ? "✓ 已安裝" : "尚未安裝"; r.State.ForeColor = ok ? Green : Color.FromArgb(194, 95, 10);
        var w = Sys.Winget() != null; r.Auto.Visible = !ok && w; if (ok || !w) r.Auto.Checked = false; r.Link.Visible = !ok;
    }
    void PageDeps() {
        var p = pages[1]; var y = 18;
        checking.SetBounds(28, y, 664, 24); checking.ForeColor = Grey; checking.Text = "正在檢查這台電腦…"; p.Controls.Add(checking); y += 34;
        foreach (var d in deps) { rows.Add(AddRow(p, d, y)); y += 68; }
        Text_(p, "其餘元件（網頁服務、人臉模型、地名資料，約 500 MB）會自動下載到安裝資料夾裡，不影響電腦上的其他程式。\n\n勾選「自動安裝」表示你同意由 Windows 套件管理員（winget）下載安裝，並接受各程式的授權條款。想自己安裝就取消勾選，按「自己下載」裝好後再按「重新檢查」。", y + 6, 96, Grey, 9.5f);
        var again = new Button { Text = "重新檢查" }; again.SetBounds(28, y + 110, 110, 32); again.Click += delegate { Check(); }; p.Controls.Add(again);
    }
    void Check() {
        checking.Text = "正在檢查這台電腦…"; next.Enabled = false; busy = false;
        ThreadPool.QueueUserWorkItem(delegate {
            foreach (var d in deps) d.Check(); ts.Check();
            BeginInvoke((Action)delegate { foreach (var r in rows) { if (r.D.Found == null) r.Auto.Checked = true; Paint_(r); } if (ts.Found == null) tsRow.Auto.Checked = true; Paint_(tsRow);
                checking.Text = deps.TrueForAll(d => d.Found != null) ? "需要的程式都有了，直接按「下一步」。" : "下面這些程式還沒安裝："; next.Enabled = true; });
        });
    }

    void PageRemote() {
        var p = pages[2];
        rNo.Text = "不用，只在這台電腦上看"; rNo.Checked = true; rNo.SetBounds(28, 16, 640, 28);
        rYes.Text = "要，用手機或別台電腦連回來看（使用 Tailscale，個人使用免費）"; rYes.SetBounds(28, 46, 640, 28); p.Controls.Add(rNo); p.Controls.Add(rYes);
        tsBox.SetBounds(0, 84, 720, 336); p.Controls.Add(tsBox);
        Text_(tsBox, "Tailscale 會把你自己的裝置連成一個私人網路，只有登入同一個帳號的裝置連得進來，不會公開在網路上。照片仍然放在這台電腦。", 0, 44, Grey, 9.5f);
        tsRow = AddRow(tsBox, ts, 54);
        Text_(tsBox, "裝好之後要做的事", 122, 24, null, 10.5f, true);
        Text_(tsBox, "1. 這台電腦：點右下角的 Tailscale 圖示 →「Log in」，用 Google、Apple 或 Microsoft 帳號登入。\n2. 手機：安裝 Tailscale App，登入「同一個帳號」並打開連線。\n3. 第一次使用要在 Tailscale 網站的 DNS 頁面，把「MagicDNS」和「HTTPS Certificates」打開。\n4. 在時地人的「設定 → 在外面用手機連線」掃描 QR code，再加到手機主畫面。", 150, 100, null, 9.5f);
        Link(tsBox, "iPhone 版 Tailscale", "https://apps.apple.com/app/tailscale/id1470499037", 28, 258, 170);
        Link(tsBox, "Android 版 Tailscale", "https://play.google.com/store/apps/details?id=com.tailscale.ipn", 204, 258, 180);
        Link(tsBox, "打開 HTTPS 的頁面", "https://login.tailscale.com/admin/dns", 392, 258, 170);
        Text_(tsBox, "現在選「不用」也沒關係，之後在「設定」隨時可以打開，教學也在那裡。", 290, 24, Grey, 9.5f);
        rYes.CheckedChanged += delegate { tsBox.Enabled = rYes.Checked; }; tsBox.Enabled = false;
    }

    void PageRun() {
        var p = pages[3];
        now.SetBounds(28, 20, 664, 26); now.Font = new Font("Microsoft JhengHei UI", 11f, FontStyle.Bold); now.ForeColor = Navy; p.Controls.Add(now);
        bar.SetBounds(28, 52, 664, 18); p.Controls.Add(bar);
        logBox.Multiline = true; logBox.ReadOnly = true; logBox.ScrollBars = ScrollBars.Vertical; logBox.BackColor = Color.FromArgb(248, 249, 252); logBox.Font = new Font("Consolas", 9f); logBox.SetBounds(28, 82, 664, 180); p.Controls.Add(logBox);
        result.SetBounds(28, 272, 664, 112); p.Controls.Add(result);
        openNow.Text = "關閉後打開時地人"; openNow.Checked = true; openNow.Visible = false; openNow.SetBounds(28, 388, 400, 26); p.Controls.Add(openNow);
    }

    void Show(int i) {
        at = i; for (var k = 0; k < 4; k++) pages[k].Visible = k == i;
        title.Text = titles[i]; stepNo.Text = "第 " + (i + 1) + " 步，共 4 步";
        back.Visible = i > 0 && i < 3; next.Enabled = true; next.Text = i == 2 ? "開始安裝" : "下一步";
        if (i == 1) Check();
    }
    void Next() {
        if (done) { Close(); return; }
        if (at == 0) {
            string full; try { full = Path.GetFullPath(dir.Text.Trim()); } catch { Warn("安裝位置不正確，請重新選擇。"); return; }
            if (Directory.Exists(Path.Combine(full, ".git"))) { Warn("這個資料夾是程式的原始資料夾，請選別的位置。"); return; }
            if (!Update_() && Directory.Exists(full) && Directory.GetFileSystemEntries(full).Length > 0) { Warn("這個資料夾裡已經有其他檔案，請選一個空的資料夾。"); return; }
            dir.Text = full; if (!PortOk()) { Warn("埠號 " + port.Value + " 已被其他程式使用，請換一個。"); return; }
        }
        if (at == 1) foreach (var r in rows) if (r.D.Required && r.D.Found == null && !r.Auto.Checked) { Warn("還缺少「" + r.D.Name + "」。請勾選「自動安裝」，或自己裝好後按「重新檢查」。"); return; }
        if (at < 2) { Show(at + 1); return; }
        Start();
    }
    void Warn(string t) { MessageBox.Show(this, t, Text, MessageBoxButtons.OK, MessageBoxIcon.Information); }

    void Start() {
        Show(3); busy = true; next.Enabled = false; result.Text = ""; logBox.Clear();
        var o = new Options { Dir = dir.Text, Port = (int)port.Value, Remote = rYes.Checked, Desktop = desktop.Checked, Autostart = autostart.Checked };
        foreach (var r in rows) if (r.D.Found == null && r.Auto.Checked) o.Install.Add(r.D);
        if (rYes.Checked && ts.Found == null && tsRow.Auto.Checked) o.Install.Add(ts);
        var t = new Thread(() => {
            string err = null; Installer ins = null;
            try { ins = new Installer(o, s => Ui(() => logBox.AppendText(s + "\r\n")), (v, s) => Ui(() => { bar.Value = v; now.Text = s; logBox.AppendText("● " + s + "\r\n"); })); ins.Go(); }
            catch (Exception e) { err = e.Message; }
            Ui(() => Finish(err, ins, o));
        }) { IsBackground = true };
        t.Start();
    }
    void Ui(Action a) { try { if (IsHandleCreated) BeginInvoke(a); } catch (InvalidOperationException) { } }
    void Finish(string err, Installer ins, Options o) {
        busy = false; next.Enabled = true;
        if (err != null) { now.Text = "沒有安裝完成"; result.ForeColor = Red; result.Text = err; next.Text = "重試"; foreach (var d in deps) d.Check(); ts.Check(); return; }
        done = true; next.Text = "完成"; cancel.Visible = false; openNow.Visible = true; result.ForeColor = ins.Warnings.Count > 0 ? Color.FromArgb(194, 95, 10) : Navy;
        result.Text = ins.Warnings.Count > 0 ? string.Join("\n", ins.Warnings.ToArray()) :
            "網址：http://127.0.0.1:" + o.Port + (o.Fresh ? "\n\n第一次使用：到「設定」選照片資料夾就會開始整理。\n從舊電腦搬過來：先到「設定 → 資料庫備份」選舊電腦的備份資料夾並「還原」，再選照片資料夾。" : "\n\n已更新完成，資料都有保留。") +
            (o.Remote ? "\n遠端連線：登入 Tailscale 後，到「設定 → 在外面用手機連線」掃描 QR code。" : "");
    }
    void Launch() {
        var d = Path.GetFullPath(dir.Text);
        try { Process.Start(new ProcessStartInfo(Path.Combine(d, @".venv\Scripts\pythonw.exe"), "\"" + Path.Combine(d, "app.pyw") + "\" --open") { UseShellExecute = false, WorkingDirectory = d }); } catch (Exception e) { Warn("無法啟動：" + e.Message); }
    }
#if SHOT
    public void Shots(string folder) {
        Show(); Action<string> snap = n => { Application.DoEvents(); using (var b = new Bitmap(Width, Height)) { DrawToBitmap(b, new Rectangle(0, 0, Width, Height)); b.Save(Path.Combine(folder, n + ".png")); } };
        snap("1"); Show(1); for (var i = 0; i < 150 && !next.Enabled; i++) { Application.DoEvents(); Thread.Sleep(100); } snap("2");
        foreach (var r in rows) { r.D.Found = null; r.Auto.Checked = true; Paint_(r); } checking.Text = "下面這些程式還沒安裝："; snap("2-missing");
        Show(2); snap("3-no"); rYes.Checked = true; ts.Found = null; tsRow.Auto.Checked = true; Paint_(tsRow); snap("3-yes");
        Show(3); now.Text = "下載並安裝需要的元件（約 200 MB）"; bar.Value = 38; logBox.Text = "● 複製程式\r\n    70 個檔案\r\n"; back.Visible = false; next.Enabled = false; snap("4");
        var o = new Options { Port = 8088, Remote = true }; Finish(null, new Installer(o, null, null), o); bar.Value = 100; now.Text = "安裝完成"; snap("4-done");
        Finish("安裝元件失敗，請確認網路正常後按「重試」。", null, o); snap("4-fail"); done = false; busy = false;
    }
#endif
}

static class Program {
    [STAThread]
    static int Main(string[] args) {
        var a = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var x in args) { var m = Regex.Match(x, @"^/(\w+)(?:=(.*))?$"); if (m.Success) a[m.Groups[1].Value] = m.Groups[2].Value.Trim('"'); }
        ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
        if (a.ContainsKey("silent")) return Silent(a);
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
#if SHOT
        using (var w = new Wizard()) w.Shots(a["shot"]);
#else
        Application.Run(new Wizard());
#endif
        return 0;
    }
    static int Silent(Dictionary<string, string> a) {
        var lines = new StringBuilder(); var code = 0; string v;
        Action<string> log = s => { lock (lines) lines.AppendLine(s); };
        try {
            if (!a.ContainsKey("dir")) throw new Exception("需要 /dir=安裝資料夾");
            var o = new Options { Silent = true, Dir = a["dir"], Port = a.TryGetValue("port", out v) ? int.Parse(v) : 8088, Remote = a.TryGetValue("remote", out v) && v == "1" };
            var i = new Installer(o, log, (n, s) => log("● " + s)); i.Go();
            foreach (var w in i.Warnings) log("注意：" + w);
        } catch (Exception e) { log("失敗：" + e.Message); code = 1; }
        if (a.TryGetValue("log", out v)) File.WriteAllText(v, lines.ToString(), Encoding.UTF8);
        return code;
    }
}
