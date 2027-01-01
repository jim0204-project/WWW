// 時地人 WWW 安裝程式。以 Windows 內建的 csc.exe（C# 5）編譯，見 tools/build_installer.py
// 執行時先到 GitHub 倉庫抓最新版的程式；連不上才用安裝檔內含的那一版。
// 靜默安裝：時地人安裝檔.exe /silent /dir=D:\WWW /port=8088 /remote=0 /log=D:\setup.log [/skip=category,places] [/files=a.zip;b.onnx] [/source=none] [/lang=en]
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
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;

/// 中文 / 英文：照 Windows 的顯示語言，左下角可以切換，靜默安裝用 /lang=en
static class Lang {
    public static bool En = !System.Globalization.CultureInfo.CurrentUICulture.Name.StartsWith("zh");
    public static string T(string zh, string en) { return En ? en : zh; }
    public static string Font { get { return En ? "Segoe UI" : "Microsoft JhengHei UI"; } }
}

class Options {
    public string Dir; public int Port = 8088; public bool Remote, Desktop = true, Autostart = true, Silent, Fresh = true;
    public List<Dep> Install = new List<Dep>(); public List<string> Skip = new List<string>(), Files = new List<string>();
}

/// 一個需要（或建議）安裝的程式
class Dep {
    public string Name, Why, WingetId, Url, Found; public bool Required; public Func<string> Find;
    public void Check() { try { Found = Find(); } catch { Found = null; } }
}

/// 一個模型或資料（清單在 tools/assets.json，跟著程式一起更新）
class Item {
    public string Id, Name, Why, Size, Page, Without; public List<string> Dest = new List<string>(), Names = new List<string>(); public List<long> Min = new List<long>();
    public bool Have(string dir) {
        for (var i = 0; i < Dest.Count; i++) { try { var f = new FileInfo(Path.Combine(dir, Dest[i].Replace('/', '\\'))); if (!f.Exists || f.Length < Min[i]) return false; } catch { return false; } }
        return true;
    }
}

/// 要安裝的程式從哪裡來：GitHub 倉庫的最新版，或安裝檔內含的那一版
static class Source {
    static readonly string[] Top = { "app.pyw", "start.bat", "requirements.txt", "README.md", "README.en.md", "LICENSE" }, Dirs = { "www/", "web/", "tools/", "assets/" };
    public static string Version = Build.Version, Page = "https://github.com/" + Build.Repo, Error; public static bool Online, NewSetup;
    public static readonly List<Item> Items = new List<Item>();
    static byte[] zip; static string prefix = "";

    public static void Load(string url) {
        using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip")) using (var m = new MemoryStream()) { s.CopyTo(m); Use(m.ToArray(), false); }
        if (url == "none") return;
        try { Use(Get(url ?? "https://codeload.github.com/" + Build.Repo + "/zip/refs/heads/main"), true); } catch (Exception e) { Error = e.Message; }
    }

    static byte[] Get(string url) {
        var r = (HttpWebRequest)WebRequest.Create(url); r.UserAgent = "ShiDiRenWWW-Setup"; r.Timeout = 15000; r.ReadWriteTimeout = 15000;
        using (var a = r.GetResponse()) using (var s = a.GetResponseStream()) using (var m = new MemoryStream()) {
            var b = new byte[65536]; int n; var end = DateTime.Now.AddSeconds(90);
            while ((n = s.Read(b, 0, b.Length)) > 0) { m.Write(b, 0, n); if (m.Length > 60 << 20 || DateTime.Now > end) throw new Exception(Lang.T("下載太久", "The download took too long")); }
            return m.ToArray();
        }
    }

    static string Text(ZipArchive z, string name) {
        var e = z.GetEntry(name); if (e == null) throw new Exception(Lang.T("倉庫裡少了 ", "The repository is missing ") + name);
        using (var r = new StreamReader(e.Open(), Encoding.UTF8)) return r.ReadToEnd();
    }

    static void Use(byte[] data, bool online) {
        using (var z = new ZipArchive(new MemoryStream(data), ZipArchiveMode.Read)) {
            var pre = "";
            if (online) { var first = z.Entries[0].FullName; pre = first.Substring(0, first.IndexOf('/') + 1); }
            var ver = Regex.Match(Text(z, pre + "www/__init__.py"), "__version__ = \"([\\d.]+)\"").Groups[1].Value;
            Text(z, pre + "app.pyw"); Text(z, pre + "requirements.txt"); Text(z, pre + "tools/setup_assets.py"); Text(z, pre + "tools/configure.py");
            var j = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(Text(z, pre + "tools/assets.json"));
            if (online) {
                if (Convert.ToInt32(j["setup"]) > Build.Setup) { NewSetup = true; return; }          // 倉庫裡的程式需要新版的安裝檔才裝得起來
                if (new Version(ver) < new Version(Version)) return;                                  // 手上的比較新
            }
            var items = new List<Item>();
            foreach (Dictionary<string, object> x in (System.Collections.IEnumerable)j["items"]) {
                var i = new Item { Id = (string)x["id"], Size = (string)x["size"], Page = (string)x["page"] };
                object e; var t = Lang.En && x.TryGetValue("en", out e) ? (Dictionary<string, object>)e : x; i.Name = (string)t["name"]; i.Why = (string)t["why"]; i.Without = (string)t["without"];
                foreach (Dictionary<string, object> f in (System.Collections.IEnumerable)x["files"]) {
                    var d = (string)f["dest"]; i.Dest.Add(d); i.Min.Add(Convert.ToInt64(f["min"])); i.Names.Add(((string)f["url"]).Substring(((string)f["url"]).LastIndexOf('/') + 1));
                }
                items.Add(i);
            }
            zip = data; prefix = pre; Version = ver; Online = online; Items.Clear(); Items.AddRange(items);
        }
    }

    /// 只取程式需要的檔案，回傳檔案數
    public static int Extract(string dir) {
        var root = Path.GetFullPath(dir).TrimEnd('\\') + "\\"; var n = 0; Directory.CreateDirectory(root);
        using (var z = new ZipArchive(new MemoryStream(zip), ZipArchiveMode.Read))
            foreach (var e in z.Entries) {
                if (!e.FullName.StartsWith(prefix) || e.FullName.EndsWith("/")) continue;
                var rel = e.FullName.Substring(prefix.Length);
                if (Array.IndexOf(Top, rel) < 0 && !Array.Exists(Dirs, d => rel.StartsWith(d))) continue;
                var to = Path.GetFullPath(Path.Combine(root, rel));
                if (!to.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception(Lang.T("程式檔案內容有誤", "The program files are not valid"));
                Directory.CreateDirectory(Path.GetDirectoryName(to));
                using (var a = e.Open()) using (var b = File.Create(to)) a.CopyTo(b);
                n++;
            }
        return n;
    }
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
    public static void Open(string url) { try { Process.Start(new ProcessStartInfo(url) { UseShellExecute = true }); } catch (Exception e) { MessageBox.Show(url + "\n\n" + e.Message, Lang.T("無法打開", "Could not open")); } }

    public static List<Dep> Deps() {
        return new List<Dep> {
            new Dep { Name = "Python 3.10", Why = Lang.T("執行本程式（3.10 到 3.12 都可以）", "Runs this program (3.10 to 3.12 all work)"), WingetId = "Python.Python.3.10", Url = "https://www.python.org/downloads/release/python-31011/", Required = true, Find = Python },
            new Dep { Name = Lang.T("Microsoft Visual C++ 執行元件", "Microsoft Visual C++ Runtime"), Why = Lang.T("人臉辨識需要；安裝時 Windows 會問是否允許變更", "For face recognition. Windows asks for permission to install it"), WingetId = "Microsoft.VCRedist.2015+.x64", Url = "https://aka.ms/vs/17/release/vc_redist.x64.exe", Required = true, Find = VcRuntime },
            new Dep { Name = "FFmpeg", Why = Lang.T("影片的縮圖、拍攝時間與播放（沒有的話影片功能不完整）", "Thumbnails, dates and playback for videos"), WingetId = "Gyan.FFmpeg", Url = "https://www.gyan.dev/ffmpeg/builds/", Find = Ffmpeg } };
    }
    public static Dep TailscaleDep() {
        return new Dep { Name = "Tailscale", Why = Lang.T("從外面用手機連回這台電腦", "Connect to this computer from your phone"), WingetId = "Tailscale.Tailscale", Url = "https://tailscale.com/download/windows", Find = Tailscale };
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
        si.EnvironmentVariables["PYTHONUTF8"] = "1"; si.EnvironmentVariables["WWW_LANG"] = Lang.En ? "en" : "zh"; si.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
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
        if (Directory.Exists(P(".git"))) throw new Exception(Lang.T("這個資料夾是程式的原始資料夾，不能把安裝檔裝在上面。請選別的資料夾。", "This is the original program folder, so it cannot be installed over. Please choose another folder."));
        o.Fresh = !Sys.Installed(o.Dir);

        step(3, Lang.T("準備安裝", "Getting ready")); StopRunning();
        var n = 0;
        foreach (var d in o.Install) {
            step(5 + 20 * n++ / Math.Max(1, o.Install.Count), Lang.T("安裝 ", "Installing ") + d.Name + Lang.T("（可能要幾分鐘，Windows 詢問時請按「是」）", " (may take a few minutes; choose Yes if Windows asks)"));
            var w = Sys.Winget();
            if (w == null) { Fail(d, Lang.T("這台電腦沒有 winget", "winget is not available on this computer")); continue; }
            var code = Run(w, "install --id " + d.WingetId + " -e --source winget --silent --accept-package-agreements --accept-source-agreements --disable-interactivity");
            d.Check();
            if (d.Found == null) Fail(d, Lang.T("安裝沒有成功，代碼 ", "the installation failed, code ") + code); else log("✓ " + d.Name);
        }
        var py = Sys.Python();
        if (py == null) throw new Exception(Lang.T("找不到可用的 Python（需要 64 位元的 3.10、3.11 或 3.12）。請先安裝 Python 再試一次。", "No suitable Python was found (64-bit 3.10, 3.11 or 3.12 is needed). Install Python and try again."));
        if (Sys.VcRuntime() == null) Warnings.Add(Lang.T("缺少 Microsoft Visual C++ 執行元件，人臉辨識可能無法使用。", "Microsoft Visual C++ Runtime is missing, so face recognition may not work."));

        step(27, Lang.T("複製程式 ", "Copying version ") + Source.Version + Lang.T("（", " (") + (Source.Online ? Lang.T("GitHub 最新版", "latest from GitHub") : Lang.T("安裝檔內含的版本", "included in this installer")) + Lang.T("）", ")")); log("    " + Source.Extract(o.Dir) + Lang.T(" 個檔案", " files"));
        step(32, Lang.T("建立執行環境", "Creating the Python environment"));
        var vpy = P(@".venv\Scripts\python.exe");
        if (!File.Exists(vpy) || Sys.Ask(vpy, "-c \"print(1)\"") != "1")
            if (Run(py, "-m venv --clear \"" + P(".venv") + "\"") != 0) throw new Exception(Lang.T("建立執行環境失敗。", "Could not create the Python environment."));
        step(38, Lang.T("下載並安裝需要的元件（約 200 MB）", "Downloading and installing components (about 200 MB)"));
        if (Run(vpy, "-m pip install --no-input --progress-bar off -r \"" + P("requirements.txt") + "\"") != 0)
            throw new Exception(Lang.T("安裝元件失敗，請確認網路正常後按「重試」。", "The components could not be installed. Check your network and press “Try again”."));
        if (Run(vpy, "-c \"import cv2, onnxruntime, numpy, rawpy, pillow_heif, fastapi, uvicorn, pystray\"") != 0)
            Warnings.Add(Lang.T("有元件無法載入，人臉辨識可能無法使用。多半是缺少 Microsoft Visual C++ 執行元件，安裝後再執行一次本安裝檔。", "Some components could not be loaded, so face recognition may not work. Usually Microsoft Visual C++ Runtime is missing. Install it and run this installer again."));
        step(70, Lang.T("準備模型與資料（只需一次）", "Getting models and data (only once)"));
        var extra = o.Skip.Count > 0 ? " --skip " + string.Join(",", o.Skip.ToArray()) : "";
        foreach (var f in o.Files) extra += " --file \"" + f + "\"";
        Run(vpy, "\"" + P(@"tools\setup_assets.py") + "\"" + extra, o.Dir);
        foreach (var i in Source.Items) if (!i.Have(o.Dir)) Warnings.Add((o.Skip.Contains(i.Id) ? Lang.T("略過了", "Skipped") : Lang.T("沒有準備好", "Not ready:")) + Lang.T("「", " “") + i.Name + Lang.T("」，", "”: ") + i.Without + Lang.T("。再執行一次本安裝檔就能補上。", ". Run this installer again to add it."));
        step(95, Lang.T("儲存設定", "Saving settings"));
        if (Run(vpy, "\"" + P(@"tools\configure.py") + "\" --port " + o.Port + " --remote " + (o.Remote ? 1 : 0) + (o.Fresh && !o.Silent ? " --lang " + (Lang.En ? "en" : "zh") : "") +
                (o.Silent ? "" : " --desktop " + (o.Desktop ? 1 : 0) + " --autostart " + (o.Autostart ? 1 : 0)), o.Dir) != 0) throw new Exception(Lang.T("儲存設定失敗。", "Could not save the settings."));
        if (!o.Silent) Registry.SetValue(@"HKEY_CURRENT_USER\Software\ShiDiRenWWW", "Dir", o.Dir);
        File.Delete(P(@"data\stopped"));
        step(100, Lang.T("安裝完成", "Installation finished"));
    }

    void Fail(Dep d, string why) { log("✗ " + d.Name + Lang.T("：", ": ") + why); if (!d.Required) Warnings.Add(d.Name + Lang.T(" 沒有安裝成功（", " was not installed (") + why + Lang.T("）。可以到 ", "). You can download it from ") + d.Url + Lang.T(" 自己下載安裝。", " and install it yourself.")); }

    /// 更新時先請正在執行的程式結束
    void StopRunning() {
        if (o.Fresh) return;
        var port = Sys.PortOf(o.Dir);
        if (port == 0) return;
        Directory.CreateDirectory(Path.Combine(o.Dir, "data")); File.WriteAllText(Path.Combine(o.Dir, @"data\stopped"), "");       // 更新期間不要被定時檢查打開
        if (Sys.PortFree(port)) return;
        try {
            var r = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/api/quit"); r.Method = "POST"; r.ContentLength = 0; r.Timeout = 8000; r.Proxy = null;
            r.GetResponse().Close();
        } catch (WebException e) {
            var h = e.Response as HttpWebResponse;
            if (h != null && (int)h.StatusCode == 409) throw new Exception(Lang.T("時地人正在整理資料夾或同步備份，請等它完成再更新。", "WWW is organizing or backing up photos. Wait until it is done, then update."));
        }
        log(Lang.T("等待時地人結束…", "Waiting for WWW to close…"));
        for (var i = 0; i < 60; i++) { if (Sys.PortFree(port)) { Thread.Sleep(2000); return; } Thread.Sleep(1000); }
        throw new Exception(Lang.T("時地人還在執行。請在右下角系統匣的圖示按右鍵選「結束 WWW」，再按「重試」。", "WWW is still running. Right-click its tray icon, choose “Quit WWW”, then press “Try again”."));
    }
}

class Wizard : Form {
    static readonly Color Navy = Color.FromArgb(18, 28, 63), Blue = Color.FromArgb(37, 99, 235), Grey = Color.FromArgb(90, 100, 125), Green = Color.FromArgb(21, 128, 58), Red = Color.FromArgb(200, 40, 40);
    readonly Panel[] pages = new Panel[5];
    readonly string[] titles = { Lang.T("安裝位置與埠號", "Location and port"), Lang.T("需要的程式", "Required programs"), Lang.T("模型與資料", "Models and data"), Lang.T("要不要從外面用手機看？", "View from your phone when away?"), Lang.T("安裝", "Install") };
    public bool Again;                                                   // 換了語言：重新開一個視窗
    int at; bool busy, done, loaded; readonly string source;
    readonly Label title = new Label(), stepNo = new Label();
    readonly Button back = new Button(), next = new Button(), cancel = new Button();
    readonly TextBox dir = new TextBox(); readonly NumericUpDown port = new NumericUpDown(); readonly Label portNote = new Label(), dirNote = new Label();
    readonly CheckBox desktop = new CheckBox(), autostart = new CheckBox(), openNow = new CheckBox();
    readonly List<Dep> deps = Sys.Deps(); readonly List<Row> rows = new List<Row>(); readonly Dep ts = Sys.TailscaleDep(); Row tsRow;
    readonly RadioButton rNo = new RadioButton(), rYes = new RadioButton(); readonly Panel tsBox = new Panel();
    readonly ProgressBar bar = new ProgressBar(); readonly Label now = new Label(), result = new Label(); readonly TextBox logBox = new TextBox();
    readonly Label checking = new Label(), verNote = new Label(); LinkLabel verLink; readonly List<MRow> models = new List<MRow>();

    class Row { public Dep D; public Label State; public CheckBox Auto; public LinkLabel Link; }
    class MRow { public Item I; public Label State; public CheckBox Auto; public LinkLabel Link; public Button Pick; public List<string> Files = new List<string>(); }

    public Wizard(string source) {
        this.source = source;
        SuspendLayout();
        AutoScaleDimensions = new SizeF(96, 96); AutoScaleMode = AutoScaleMode.Dpi;
        Font = new Font(Lang.Font, 10f); Text = Lang.T("時地人 WWW 安裝程式", "WWW: When, Where, Who Setup"); ClientSize = new Size(720, 560);
        FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; StartPosition = FormStartPosition.CenterScreen; BackColor = Color.White;
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);

        var head = new Panel { Bounds = new Rectangle(0, 0, 720, 76), BackColor = Navy };
        var pic = new PictureBox { Bounds = new Rectangle(20, 14, 48, 48), SizeMode = PictureBoxSizeMode.Zoom, Image = Image.FromStream(Assembly.GetExecutingAssembly().GetManifestResourceStream("icon.png")) };
        title.SetBounds(82, 12, 610, 32); title.ForeColor = Color.White; title.Font = new Font(Lang.Font, 15f, FontStyle.Bold);
        stepNo.SetBounds(84, 46, 600, 20); stepNo.ForeColor = Color.FromArgb(170, 185, 225); stepNo.Font = new Font(Lang.Font, 9f);
        head.Controls.AddRange(new Control[] { pic, title, stepNo }); Controls.Add(head);
        for (var i = 0; i < 5; i++) { pages[i] = new Panel { Bounds = new Rectangle(0, 76, 720, 420), Visible = false }; Controls.Add(pages[i]); }
        var foot = new Panel { Bounds = new Rectangle(0, 496, 720, 64), BackColor = Color.FromArgb(244, 246, 251) };
        Btn(cancel, Lang.T("取消", "Cancel"), 24, Color.White, Navy); Btn(back, Lang.T("上一步", "Back"), 440, Color.White, Navy); Btn(next, Lang.T("下一步", "Next"), 570, Blue, Color.White);
        var sw = new LinkLabel { Text = Lang.En ? "中文" : "English", LinkColor = Blue }; sw.SetBounds(164, 22, 90, 24); sw.LinkClicked += delegate { if (busy || done) return; Lang.En = !Lang.En; Again = true; Close(); };
        foot.Controls.AddRange(new Control[] { cancel, sw, back, next }); Controls.Add(foot);
        cancel.Click += delegate { Close(); }; back.Click += delegate { Show(at - 1); }; next.Click += delegate { Next(); };

        PageWhere(); PageDeps(); PageRemote(); PageRun();   // 模型頁要等清單下載好，見 Loaded()
        ResumeLayout(false); PerformLayout();
        FormClosing += (s, e) => { if (busy && MessageBox.Show(this, Lang.T("正在安裝，確定要中止嗎？之後可以再執行一次安裝檔接著裝。", "Installation is running. Stop it? You can run the installer again later to continue."), Text, MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) e.Cancel = true; else if (done && openNow.Checked) Launch(); };
        Show(0);
        Shown += delegate { ThreadPool.QueueUserWorkItem(delegate { Source.Load(this.source); Ui(Loaded); }); };
    }

    /// 查好最新版之後：顯示版本、依清單排出模型頁
    void Loaded() {
        loaded = true; PageModels(); DirChanged(); if (at == 0) next.Enabled = true;
        if (Source.Online) { verNote.ForeColor = Green; verNote.Text = Lang.T("✓ 會安裝最新版 ", "✓ Will install the latest version, ") + Source.Version + Lang.T("（剛從 GitHub 下載）", " (just downloaded from GitHub)"); }
        else if (Source.NewSetup) { verNote.ForeColor = Color.FromArgb(194, 95, 10); verNote.Text = Lang.T("這個安裝檔太舊了，只能安裝 ", "This installer is too old and can only install ") + Source.Version + Lang.T("。建議下載新的安裝檔再執行：", ". Please download the new one:"); verLink.Visible = true; }
        else if (Source.Error != null) { verNote.ForeColor = Color.FromArgb(194, 95, 10); verNote.Text = Lang.T("連不上 GitHub，會安裝這個安裝檔內含的 ", "Cannot reach GitHub. Will install the included version, ") + Source.Version + Lang.T("。", "."); }
        else { verNote.ForeColor = Grey; verNote.Text = Lang.T("會安裝 ", "Will install ") + Source.Version; }
    }

    static void Btn(Button b, string t, int x, Color bg, Color fg) { b.Text = t; b.SetBounds(x, 14, 124, 36); b.FlatStyle = FlatStyle.Flat; b.BackColor = bg; b.ForeColor = fg; b.FlatAppearance.BorderColor = Color.FromArgb(205, 212, 228); }
    static Label Text_(Control p, string t, int y, int h, Color? c = null, float size = 10f, bool bold = false, int x = 28, int w = 664) {
        var l = new Label { Text = t, ForeColor = c ?? Navy, Font = new Font(Lang.Font, size, bold ? FontStyle.Bold : FontStyle.Regular) }; l.SetBounds(x, y, w, h); p.Controls.Add(l); return l;
    }
    static LinkLabel Link(Control p, string t, string url, int x, int y, int w) { var l = new LinkLabel { Text = t, LinkColor = Blue }; l.SetBounds(x, y, w, 24); l.LinkClicked += delegate { Sys.Open(url); }; p.Controls.Add(l); return l; }

    void PageWhere() {
        var p = pages[0];
        Text_(p, Lang.T("安裝到哪個資料夾", "Install in this folder"), 22, 24, null, 10.5f, true);
        dir.SetBounds(30, 50, 540, 28); p.Controls.Add(dir);
        var b = new Button { Text = Lang.T("瀏覽…", "Browse…") }; b.SetBounds(582, 48, 108, 32); p.Controls.Add(b);
        b.Click += delegate { using (var d = new FolderBrowserDialog { Description = Lang.T("選擇安裝位置", "Choose where to install"), SelectedPath = Directory.Exists(dir.Text) ? dir.Text : "" }) if (d.ShowDialog(this) == DialogResult.OK) dir.Text = Directory.GetFileSystemEntries(d.SelectedPath).Length == 0 || Sys.Installed(d.SelectedPath) ? d.SelectedPath : Path.Combine(d.SelectedPath, "ShiDiRenWWW"); };
        dirNote.SetBounds(28, 84, 664, 44); dirNote.ForeColor = Grey; p.Controls.Add(dirNote);
        Text_(p, Lang.T("埠號（網址最後面的數字）", "Port (the number at the end of the address)"), 142, 24, null, 10.5f, true);
        port.Minimum = 1024; port.Maximum = 65535; port.SetBounds(30, 170, 110, 28); p.Controls.Add(port);
        portNote.SetBounds(154, 173, 530, 24); p.Controls.Add(portNote);
        Text_(p, Lang.T("不確定就用預設的 8088。這台電腦有別的程式用到同一個埠號時才需要換，裝好後也能在「設定」更改。", "If unsure, keep 8088. Change it only if another program uses the same port. You can also change it later in Settings."), 204, 44, Grey);
        desktop.Text = Lang.T("在桌面建立捷徑", "Create a desktop shortcut"); desktop.Checked = true; desktop.SetBounds(30, 268, 400, 28); p.Controls.Add(desktop);
        autostart.Text = Lang.T("開機後自動檢查並啟動（要從手機看照片時建議打開）", "Start with Windows and keep running (best for viewing from your phone)"); autostart.Checked = true; autostart.SetBounds(30, 300, 640, 28); p.Controls.Add(autostart);
        verNote.SetBounds(28, 352, 664, 24); verNote.ForeColor = Grey; verNote.Text = Lang.T("正在向 GitHub 查詢最新版…", "Checking GitHub for the latest version…"); p.Controls.Add(verNote);
        verLink = Link(p, Lang.T("打開下載頁面", "Open the download page"), Source.Page, 28, 378, 300); verLink.Visible = false;
        var old = Registry.GetValue(@"HKEY_CURRENT_USER\Software\ShiDiRenWWW", "Dir", null) as string;
        dir.TextChanged += delegate { DirChanged(); }; port.ValueChanged += delegate { PortChanged(); };
        port.Value = Sys.FreePort(8088);
        dir.Text = old != null && Sys.Installed(old) ? old : Path.Combine(Sys.LocalApp, @"Programs\ShiDiRenWWW");
        PortChanged();
    }
    bool Update_() { try { return Sys.Installed(dir.Text); } catch { return false; } }
    void DirChanged() {
        if (Update_()) { dirNote.ForeColor = Green; dirNote.Text = Lang.T("這裡已經裝過，會更新成 ", "Already installed here. It will be updated to ") + Source.Version + Lang.T(" 版。照片索引、人名和設定都會保留。", ". Your photo index, names and settings are kept."); var n = Sys.PortOf(dir.Text); if (n >= 1024) port.Value = n; }
        else { dirNote.ForeColor = Grey; dirNote.Text = Lang.T("需要約 1.5 GB，之後縮圖會再用到一些空間。你的照片不會被搬動。", "Needs about 1.5 GB, plus some space for thumbnails later. Your photos are not moved."); }
    }
    bool PortOk() { var n = (int)port.Value; return Sys.PortFree(n) || Update_() && Sys.PortOf(dir.Text) == n; }
    void PortChanged() {
        var ok = PortOk(); portNote.ForeColor = ok ? Green : Red;
        portNote.Text = ok ? Lang.T("✓ 可以使用，網址會是 http://127.0.0.1:", "✓ Available. The address will be http://127.0.0.1:") + port.Value : Lang.T("✗ 已被其他程式使用，可以改用 ", "✗ Used by another program. You could use ") + Sys.FreePort((int)port.Value + 1);
    }

    Row AddRow(Control p, Dep d, int y) {
        var r = new Row { D = d };
        Text_(p, d.Name + (d.Required ? "" : Lang.T("（建議）", " (recommended)")), y, 24, null, 10.5f, true, 28, 400);
        Text_(p, d.Why, y + 25, 22, Grey, 9.5f, false, 28, 420);
        r.State = Text_(p, "", y, 24, null, 10f, true, 450, 240);
        r.Auto = new CheckBox { Text = Lang.T("自動安裝", "Install"), Checked = true, Visible = false }; r.Auto.SetBounds(450, y + 24, 100, 24); p.Controls.Add(r.Auto);
        r.Link = Link(p, Lang.T("自己下載", "Download"), d.Url, 560, y + 26, 120); r.Link.Visible = false;
        return r;
    }
    void Paint_(Row r) {
        var ok = r.D.Found != null; r.State.Text = ok ? Lang.T("✓ 已安裝", "✓ Installed") : Lang.T("尚未安裝", "Not installed"); r.State.ForeColor = ok ? Green : Color.FromArgb(194, 95, 10);
        var w = Sys.Winget() != null; r.Auto.Visible = !ok && w; if (ok || !w) r.Auto.Checked = false; r.Link.Visible = !ok;
    }
    void PageDeps() {
        var p = pages[1]; var y = 18;
        checking.SetBounds(28, y, 664, 24); checking.ForeColor = Grey; checking.Text = Lang.T("正在檢查這台電腦…", "Checking this computer…"); p.Controls.Add(checking); y += 34;
        foreach (var d in deps) { rows.Add(AddRow(p, d, y)); y += 68; }
        Text_(p, Lang.T("程式用到的 Python 套件（約 200 MB）會自動裝在安裝資料夾裡，不影響電腦上的其他程式。模型在下一步選擇。\n\n勾選「自動安裝」表示你同意由 Windows 套件管理員（winget）下載安裝，並接受各程式的授權條款。想自己安裝就取消勾選，按「自己下載」裝好後再按「重新檢查」。", "Python packages (about 200 MB) go into the install folder and do not affect other programs. Models come next.\n\nTicking “Install” means you agree that the Windows Package Manager (winget) downloads and installs the program, and you accept its license. To do it yourself, untick it, press “Download”, install it, then press “Check again”."), y + 6, 96, Grey, 9.5f);
        var again = new Button { Text = Lang.T("重新檢查", "Check again") }; again.SetBounds(28, y + 110, 110, 32); again.Click += delegate { Check(); }; p.Controls.Add(again);
    }
    void Check() {
        checking.Text = Lang.T("正在檢查這台電腦…", "Checking this computer…"); next.Enabled = false; busy = false;
        ThreadPool.QueueUserWorkItem(delegate {
            foreach (var d in deps) d.Check(); ts.Check();
            BeginInvoke((Action)delegate { foreach (var r in rows) { if (r.D.Found == null) r.Auto.Checked = true; Paint_(r); } if (ts.Found == null) tsRow.Auto.Checked = true; Paint_(tsRow);
                checking.Text = deps.TrueForAll(d => d.Found != null) ? Lang.T("需要的程式都有了，直接按「下一步」。", "Everything is here. Press “Next”.") : Lang.T("下面這些程式還沒安裝：", "These programs are not installed yet:"); next.Enabled = true; });
        });
    }

    void PageModels() {
        var p = pages[2]; var y = 48;
        Text_(p, Lang.T("模型只會下載到這台電腦，照片不會傳出去。取消勾選也能安裝，只是少了那個功能，以後再執行一次安裝檔就能補上。", "Models are downloaded to this computer and your photos never leave it. You can untick any of them; only that feature is missing, and running the installer again adds it."), 8, 40, Grey, 9.5f);
        foreach (var i in Source.Items) {
            var r = new MRow { I = i };
            Text_(p, i.Name, y, 24, null, 10.5f, true, 28, 330); Text_(p, i.Why, y + 24, 22, Grey, 9f, false, 28, 640);
            r.State = Text_(p, "", y, 24, null, 10f, true, 360, 330);
            r.Auto = new CheckBox { Text = Lang.T("自動下載（", "Get it (") + i.Size + Lang.T("）", ")"), Checked = true }; r.Auto.SetBounds(26, y + 46, 180, 26); p.Controls.Add(r.Auto);
            r.Link = Link(p, Lang.T("自己下載", "Download"), i.Page, 214, y + 49, 76);
            r.Pick = new Button { Text = Lang.T("選擇下載好的檔案…", "Choose a file…"), FlatStyle = FlatStyle.System }; r.Pick.SetBounds(296, y + 45, 160, 28); p.Controls.Add(r.Pick);
            var row = r; r.Pick.Click += delegate { Pick(row); }; r.Auto.CheckedChanged += delegate { PaintM(row); };
            models.Add(r); y += 84;
        }
        Text_(p, Lang.T("按「自己下載」會用瀏覽器打開，下載後不用解壓縮，按「選擇下載好的檔案」選它就好（可以一次選多個）。", "“Download” opens your browser. Do not unzip the file; just pick it with “Choose a file” (several at once is fine)."), y + 2, 24, Grey, 9f);
    }
    void Pick(MRow r) {
        using (var d = new OpenFileDialog { Title = Lang.T("選擇：", "Choose: ") + string.Join(Lang.T("、", ", "), r.I.Names.ToArray()), Multiselect = true, Filter = Lang.T("模型與資料|*.zip;*.onnx;*.txt|所有檔案|*.*", "Models and data|*.zip;*.onnx;*.txt|All files|*.*") }) {
            if (d.ShowDialog(this) != DialogResult.OK) return;
            r.Files.Clear(); var bad = new List<string>();
            foreach (var f in d.FileNames) {
                var n = Path.GetFileName(f).ToLowerInvariant(); var ok = false;
                foreach (var x in r.I.Names) ok |= x.ToLowerInvariant() == n;
                foreach (var x in r.I.Dest) ok |= x.Substring(x.LastIndexOf('/') + 1).ToLowerInvariant() == n;
                if (ok) r.Files.Add(f); else bad.Add(Path.GetFileName(f));
            }
            if (bad.Count > 0) Warn(Lang.T("這些檔案不是「", "These files are not needed for “") + r.I.Name + Lang.T("」需要的：\n", "”:\n") + string.Join("\n", bad.ToArray()) + Lang.T("\n\n需要的檔名是：\n", "\n\nThe files needed are:\n") + string.Join("\n", r.I.Names.ToArray()));
            if (r.Files.Count > 0) r.Auto.Checked = r.Files.Count < r.I.Dest.Count;              // 只選了一部分時，其餘的自動下載
            PaintM(r);
        }
    }
    void PaintM(MRow r) {
        var have = r.I.Have(dir.Text); r.Auto.Enabled = r.Link.Enabled = r.Pick.Enabled = !have; var c = Green;
        if (have) r.State.Text = Lang.T("✓ 已經有了", "✓ Already here");
        else if (r.Files.Count > 0) r.State.Text = Lang.T("✓ 會使用你選的 ", "✓ Will use your ") + r.Files.Count + Lang.T(" 個檔案", " files") + (r.Files.Count < r.I.Dest.Count && r.Auto.Checked ? Lang.T("，其餘自動下載", ", downloads the rest") : "");
        else if (r.Auto.Checked) { r.State.Text = Lang.T("會自動下載", "Will be downloaded"); c = Blue; }
        else { r.State.Text = Lang.T("略過：", "Skipped: ") + r.I.Without; c = Color.FromArgb(194, 95, 10); }
        r.State.ForeColor = c;
    }

    void PageRemote() {
        var p = pages[3];
        rNo.Text = Lang.T("不用，只在這台電腦上看", "No, only on this computer"); rNo.Checked = true; rNo.SetBounds(28, 16, 640, 28);
        rYes.Text = Lang.T("要，用手機或別台電腦連回來看（使用 Tailscale，個人使用免費）", "Yes, from my phone or another computer (uses Tailscale, free for personal use)"); rYes.SetBounds(28, 46, 640, 28); p.Controls.Add(rNo); p.Controls.Add(rYes);
        tsBox.SetBounds(0, 84, 720, 336); p.Controls.Add(tsBox);
        Text_(tsBox, Lang.T("Tailscale 會把你自己的裝置連成一個私人網路，只有登入同一個帳號的裝置連得進來，不會公開在網路上。照片仍然放在這台電腦。", "Tailscale links your own devices in a private network. Only devices signed in to the same account can connect, and nothing is open to the internet. Your photos stay on this computer."), 0, 44, Grey, 9.5f);
        tsRow = AddRow(tsBox, ts, 54);
        Text_(tsBox, Lang.T("裝好之後要做的事", "After installing"), 122, 24, null, 10.5f, true);
        Text_(tsBox, Lang.T("1. 這台電腦：點右下角的 Tailscale 圖示 →「Log in」，用 Google、Apple 或 Microsoft 帳號登入。\n2. 手機：安裝 Tailscale App，登入「同一個帳號」並打開連線。\n3. 第一次使用要在 Tailscale 網站的 DNS 頁面，把「MagicDNS」和「HTTPS Certificates」打開。\n4. 在時地人的「設定 → 在外面用手機連線」掃描 QR code，再加到手機主畫面。", "1. This computer: click the Tailscale tray icon → “Log in” with Google, Apple or Microsoft.\n2. Phone: install the Tailscale app, sign in with the same account and connect.\n3. First time only: on Tailscale’s DNS page, turn on “MagicDNS” and “HTTPS Certificates”.\n4. In WWW, open Settings → “View from your phone anywhere”, scan the QR code and add it to your home screen."), 150, 100, null, 9.5f);
        Link(tsBox, Lang.T("iPhone 版 Tailscale", "Tailscale for iPhone"), "https://apps.apple.com/app/tailscale/id1470499037", 28, 258, 170);
        Link(tsBox, Lang.T("Android 版 Tailscale", "Tailscale for Android"), "https://play.google.com/store/apps/details?id=com.tailscale.ipn", 204, 258, 180);
        Link(tsBox, Lang.T("打開 HTTPS 的頁面", "Turn on HTTPS"), "https://login.tailscale.com/admin/dns", 392, 258, 170);
        Text_(tsBox, Lang.T("現在選「不用」也沒關係，之後在「設定」隨時可以打開，教學也在那裡。", "You can also choose “No” now and turn it on later in Settings, where the guide is."), 290, 24, Grey, 9.5f);
        rYes.CheckedChanged += delegate { tsBox.Enabled = rYes.Checked; }; tsBox.Enabled = false;
    }

    void PageRun() {
        var p = pages[4];
        now.SetBounds(28, 20, 664, 26); now.Font = new Font(Lang.Font, 11f, FontStyle.Bold); now.ForeColor = Navy; p.Controls.Add(now);
        bar.SetBounds(28, 52, 664, 18); p.Controls.Add(bar);
        logBox.Multiline = true; logBox.ReadOnly = true; logBox.ScrollBars = ScrollBars.Vertical; logBox.BackColor = Color.FromArgb(248, 249, 252); logBox.Font = new Font("Consolas", 9f); logBox.SetBounds(28, 82, 664, 180); p.Controls.Add(logBox);
        result.SetBounds(28, 272, 664, 112); p.Controls.Add(result);
        openNow.Text = Lang.T("關閉後打開時地人", "Open WWW when I close this"); openNow.Checked = true; openNow.Visible = false; openNow.SetBounds(28, 388, 400, 26); p.Controls.Add(openNow);
    }

    void Show(int i) {
        at = i; for (var k = 0; k < 5; k++) pages[k].Visible = k == i;
        title.Text = titles[i]; stepNo.Text = Lang.T("第 ", "Step ") + (i + 1) + Lang.T(" 步，共 5 步", " of 5");
        back.Visible = i > 0 && i < 4; next.Enabled = i > 0 || loaded; next.Text = i == 3 ? Lang.T("開始安裝", "Install") : Lang.T("下一步", "Next");
        if (i == 1) Check(); if (i == 2) foreach (var r in models) PaintM(r);
    }
    void Next() {
        if (done) { Close(); return; }
        if (at == 0) {
            string full; try { full = Path.GetFullPath(dir.Text.Trim()); } catch { Warn(Lang.T("安裝位置不正確，請重新選擇。", "That location is not valid. Please choose again.")); return; }
            if (Directory.Exists(Path.Combine(full, ".git"))) { Warn(Lang.T("這個資料夾是程式的原始資料夾，請選別的位置。", "This is the original program folder. Please choose another place.")); return; }
            if (!Update_() && Directory.Exists(full) && Directory.GetFileSystemEntries(full).Length > 0) { Warn(Lang.T("這個資料夾裡已經有其他檔案，請選一個空的資料夾。", "This folder already has other files in it. Please choose an empty one.")); return; }
            dir.Text = full; if (!PortOk()) { Warn(Lang.T("埠號 ", "Port ") + port.Value + Lang.T(" 已被其他程式使用，請換一個。", " is used by another program. Please choose another.")); return; }
        }
        if (at == 1) foreach (var r in rows) if (r.D.Required && r.D.Found == null && !r.Auto.Checked) { Warn(Lang.T("還缺少「", "Still missing: “") + r.D.Name + Lang.T("」。請勾選「自動安裝」，或自己裝好後按「重新檢查」。", "”. Tick “Install”, or install it yourself and press “Check again”.")); return; }
        if (at < 3) { Show(at + 1); return; }
        Start();
    }
    void Warn(string t) { MessageBox.Show(this, t, Text, MessageBoxButtons.OK, MessageBoxIcon.Information); }

    void Start() {
        Show(4); busy = true; next.Enabled = false; result.Text = ""; logBox.Clear();
        var o = new Options { Dir = dir.Text, Port = (int)port.Value, Remote = rYes.Checked, Desktop = desktop.Checked, Autostart = autostart.Checked };
        foreach (var r in rows) if (r.D.Found == null && r.Auto.Checked) o.Install.Add(r.D);
        if (rYes.Checked && ts.Found == null && tsRow.Auto.Checked) o.Install.Add(ts);
        foreach (var r in models) if (!r.I.Have(o.Dir)) { if (!r.Auto.Checked) o.Skip.Add(r.I.Id); o.Files.AddRange(r.Files); }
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
        if (err != null) { now.Text = Lang.T("沒有安裝完成", "Installation did not finish"); result.ForeColor = Red; result.Text = err; next.Text = Lang.T("重試", "Try again"); foreach (var d in deps) d.Check(); ts.Check(); return; }
        done = true; next.Text = Lang.T("完成", "Finish"); cancel.Visible = false; openNow.Visible = true; result.ForeColor = ins.Warnings.Count > 0 ? Color.FromArgb(194, 95, 10) : Navy;
        result.Text = ins.Warnings.Count > 0 ? string.Join("\n", ins.Warnings.ToArray()) :
            Lang.T("網址：http://127.0.0.1:", "Address: http://127.0.0.1:") + o.Port + (o.Fresh ? Lang.T("\n\n第一次使用：到「設定」選照片資料夾就會開始整理。\n從舊電腦搬過來：先到「設定 → 資料庫備份」選舊電腦的備份資料夾並「還原」，再選照片資料夾。", "\n\nFirst time: choose your photo folder in Settings to begin.\nMoving from an old computer: in Settings → “Database backup”, choose the old backup folder and restore it, then choose the photo folder.") : Lang.T("\n\n已更新完成，資料都有保留。", "\n\nUpdated. All your data is still here.")) +
            (o.Remote ? Lang.T("\n遠端連線：登入 Tailscale 後，到「設定 → 在外面用手機連線」掃描 QR code。", "\nRemote access: sign in to Tailscale, then scan the QR code in Settings → “View from your phone anywhere”.") : "");
    }
    void Launch() {
        var d = Path.GetFullPath(dir.Text);
        try { Process.Start(new ProcessStartInfo(Path.Combine(d, @".venv\Scripts\pythonw.exe"), "\"" + Path.Combine(d, "app.pyw") + "\" --open") { UseShellExecute = false, WorkingDirectory = d }); } catch (Exception e) { Warn(Lang.T("無法啟動：", "Could not start: ") + e.Message); }
    }
#if SHOT
    public void Shots(string folder) {
        Show(); Action<string> snap = n => { Application.DoEvents(); using (var b = new Bitmap(Width, Height)) { DrawToBitmap(b, new Rectangle(0, 0, Width, Height)); b.Save(Path.Combine(folder, n + ".png")); } };
        snap("1-wait"); for (var i = 0; i < 200 && !loaded; i++) { Application.DoEvents(); Thread.Sleep(100); } snap("1"); var seen = "" + at; while (at < 3) { next.PerformClick(); for (var i = 0; i < 150 && !next.Enabled; i++) { Application.DoEvents(); Thread.Sleep(100); } seen += "," + at; } back.PerformClick(); seen += "," + at; PaintM(models[0]); File.WriteAllText(Path.Combine(folder, "nav.txt"), seen); Show(1); for (var i = 0; i < 150 && !next.Enabled; i++) { Application.DoEvents(); Thread.Sleep(100); } snap("2");
        foreach (var r in rows) { r.D.Found = null; r.Auto.Checked = true; Paint_(r); } checking.Text = "下面這些程式還沒安裝："; snap("2-missing");
        Show(2); snap("3-models"); models[2].Auto.Checked = false; models[1].Files.Add("x"); models[1].Auto.Checked = false; PaintM(models[1]); snap("3-mixed"); Show(3); snap("4-no"); rYes.Checked = true; ts.Found = null; tsRow.Auto.Checked = true; Paint_(tsRow); snap("4-yes");
        Show(4); now.Text = "下載並安裝需要的元件（約 200 MB）"; bar.Value = 38; logBox.Text = "● 複製程式\r\n    70 個檔案\r\n"; back.Visible = false; next.Enabled = false; snap("5");
        var o = new Options { Port = 8088, Remote = true }; Finish(null, new Installer(o, null, null), o); bar.Value = 100; now.Text = "安裝完成"; snap("5-done");
        Finish("安裝元件失敗，請確認網路正常後按「重試」。", null, o); snap("5-fail"); done = false; busy = false;
    }
#endif
}

static class Program {
    [STAThread]
    static int Main(string[] args) {
        var a = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var x in args) { var m = Regex.Match(x, @"^/(\w+)(?:=(.*))?$"); if (m.Success) a[m.Groups[1].Value] = m.Groups[2].Value.Trim('"'); }
        ServicePointManager.SecurityProtocol |= (SecurityProtocolType)3072;
        if (a.ContainsKey("lang")) Lang.En = a["lang"] == "en";
        if (a.ContainsKey("silent")) return Silent(a);
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
#if SHOT
        using (var w = new Wizard(a.ContainsKey("source") ? a["source"] : null)) w.Shots(a["shot"]);
#else
        for (var again = true; again;) { var w = new Wizard(a.ContainsKey("source") ? a["source"] : null); Application.Run(w); again = w.Again; }
#endif
        return 0;
    }
    static int Silent(Dictionary<string, string> a) {
        var lines = new StringBuilder(); var code = 0; string v;
        Action<string> log = s => { lock (lines) lines.AppendLine(s); };
        try {
            if (!a.ContainsKey("dir")) throw new Exception(Lang.T("需要 /dir=安裝資料夾", "/dir=install-folder is required"));
            var o = new Options { Silent = true, Dir = a["dir"], Port = a.TryGetValue("port", out v) ? int.Parse(v) : 8088, Remote = a.TryGetValue("remote", out v) && v == "1" };
            if (a.TryGetValue("skip", out v)) o.Skip.AddRange(v.Split(','));
            if (a.TryGetValue("files", out v)) o.Files.AddRange(v.Split(';'));
            Source.Load(a.TryGetValue("source", out v) ? v : null);
            log(Lang.T("版本 ", "Version ") + Source.Version + (Source.Online ? Lang.T("（GitHub 最新版）", " (latest from GitHub)") : Lang.T("（安裝檔內含）", " (included in the installer)")) + (Source.Error != null ? Lang.T(" 連不上 GitHub：", " Cannot reach GitHub: ") + Source.Error : "") + (Source.NewSetup ? Lang.T(" 安裝檔太舊", " The installer is too old") : ""));
            var i = new Installer(o, log, (n, s) => log("● " + s)); i.Go();
            foreach (var w in i.Warnings) log(Lang.T("注意：", "Note: ") + w);
        } catch (Exception e) { log(Lang.T("失敗：", "Failed: ") + e.Message); code = 1; }
        if (a.TryGetValue("log", out v)) File.WriteAllText(v, lines.ToString(), Encoding.UTF8);
        return code;
    }
}
