// Windows desktop entry point for the installed, loopback-only Studio.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("Simplibator Studio")]
[assembly: AssemblyProduct("Simplibator Studio")]
[assembly: AssemblyDescription("Launch the local Studio workspace")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class StudioLauncher
{
    const string Installed = @"C:\AI-Studio\Studio";
    static readonly string Nearby = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
    static readonly bool Portable = !String.Equals(Nearby, Installed, StringComparison.OrdinalIgnoreCase)
        && (File.Exists(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Studio.ps1"))
            || Directory.Exists(Path.Combine(Nearby, "runtime")) || Directory.Exists(Path.Combine(Nearby, "studio")));
    static readonly string Home = Portable ? Nearby : Installed;
    static readonly string Script = Home + @"\launch\Studio.ps1";
    static readonly string Python = Portable ? Home + @"\runtime\python.exe"
        : @"C:\AI-Studio\ComfyUI\ComfyUI_windows_portable\python_embeded\python.exe";
    static readonly string Root = Portable ? "http://127.0.0.1:8191" : "http://127.0.0.1:8190";
    static readonly string Projects = Root + "/projects.html";
    const int CatalogLimit = 2097152;
    static readonly string Shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");

    static bool Regular(string path)
    {
        if (!Path.IsPathRooted(path) || path.StartsWith(@"\\") || !File.Exists(path)) return false;
        var file = new FileInfo(path);
        if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || file.Length == 0) return false;
        for (var dir = file.Directory; dir != null; dir = dir.Parent)
            if ((dir.Attributes & FileAttributes.ReparsePoint) != 0) return false;
        return true;
    }

    static string Edge()
    {
        foreach (var location in new[] { Environment.SpecialFolder.ProgramFilesX86, Environment.SpecialFolder.ProgramFiles })
        {
            string folder = Environment.GetFolderPath(location);
            if (String.IsNullOrEmpty(folder)) continue;
            string path = Path.Combine(folder, @"Microsoft\Edge\Application\msedge.exe");
            if (Regular(path)) return path;
        }
        return null;
    }

    static int ValidateInstall()
    {
        foreach (var file in new[] { Shell, Script, Python, Home + @"\studio\server.py",
            Home + @"\studio\web\projects.html", Home + @"\studio\web\projects.mjs" })
            if (!Regular(file)) return 3;
        using (var input = File.OpenRead(Script))
        using (var hash = SHA256.Create())
        {
            if (input.Length > 65536) return 4;
            var actual = BitConverter.ToString(hash.ComputeHash(input)).Replace("-", "");
            if (actual != (Portable ? StudioScript.Portable : StudioScript.Installed)) return 4;
        }
        return 0;
    }

    static string ReadLocal(string path, string mime, int limit)
    {
        var request = (HttpWebRequest)WebRequest.Create(Root + path);
        request.Proxy = null;
        request.AllowAutoRedirect = false;
        request.KeepAlive = false;
        request.Timeout = 3000;
        request.ReadWriteTimeout = 2000;
        request.MaximumResponseHeadersLength = 16;
        var elapsed = Stopwatch.StartNew();
        using (var response = (HttpWebResponse)request.GetResponse())
        {
            if (response.StatusCode != HttpStatusCode.OK || response.ContentLength <= 0 ||
                response.ContentLength > limit ||
                !String.Equals(response.ContentType.Split(';')[0].Trim(), mime, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException();
            var bytes = new byte[(int)response.ContentLength];
            using (var stream = response.GetResponseStream())
            {
                for (int position = 0; position < bytes.Length;)
                {
                    if (elapsed.ElapsedMilliseconds > 4500) throw new TimeoutException();
                    int count = stream.Read(bytes, position, bytes.Length - position);
                    if (count < 1) throw new EndOfStreamException();
                    position += count;
                }
            }
            return new UTF8Encoding(false, true).GetString(bytes);
        }
    }

    static bool Compatible(string health, string catalog, string page)
    {
        var json = new JavaScriptSerializer { MaxJsonLength = CatalogLimit, RecursionLimit = 12 };
        var info = json.DeserializeObject(health) as Dictionary<string, object>;
        var list = json.DeserializeObject(catalog) as Dictionary<string, object>;
        object app, schema, projects;
        return info != null && info.TryGetValue("app", out app) && Object.Equals(app, "local-creative-studio") &&
            list != null && list.TryGetValue("schema", out schema) && Object.Equals(schema, 1) &&
            list.TryGetValue("projects", out projects) && projects is object[] &&
            page.Contains("Simplibator") && page.Contains("projects.mjs");
    }

    static bool Ready()
    {
        try
        {
            return Compatible(ReadLocal("/api/health", "application/json", 4096),
                ReadLocal("/api/projects", "application/json", CatalogLimit),
                ReadLocal("/projects.html", "text/html", 262144));
        }
        catch (Exception) { return false; }
    }

    static bool SelfTest()
    {
        const string health = "{\"app\":\"local-creative-studio\"}";
        const string projects = "{\"schema\":1,\"projects\":[]}";
        const string page = "Simplibator projects.mjs";
        return Compatible(health, projects, page)
            && !Compatible("{}", projects, page)
            && !Compatible(health, "{\"schema\":2,\"projects\":[]}", page)
            && !Compatible(health, "{\"schema\":1,\"projects\":null}", page)
            && !Compatible(health, projects, "<html></html>");
    }

    static int StartLocal()
    {
        var start = new ProcessStartInfo(Shell,
            "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + Script + "\" -NoBrowser")
        {
            WorkingDirectory = Path.GetDirectoryName(Shell),
            UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden
        };
        start.EnvironmentVariables["PATH"] = start.WorkingDirectory + ";" + Environment.GetEnvironmentVariable("PATH");
        using (var launcher = Process.Start(start))
        {
            if (!launcher.WaitForExit(90000)) return 6;
            if (launcher.ExitCode != 0) return 5;
        }
        return Ready() ? 0 : 7;
    }

    static bool OpenProjects()
    {
        try
        {
            string edge = Edge();
            if (edge != null)
            {
                using (Process.Start(new ProcessStartInfo(edge, "--app=" + Projects)
                    { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(edge) }))
                    return true;
            }
        }
        catch (Exception) { /* Fall back to the registered HTTP handler. */ }
        try
        {
            using (Process.Start(new ProcessStartInfo(Projects) { UseShellExecute = true }))
                return true;
        }
        catch (Exception) { return false; }
    }

    static string ErrorMessage(int code)
    {
        bool uk = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "uk";
        if (Portable && code == 3)
            return uk ? "Розпакуй усю папку Studio на локальний диск. Перевір наявність Windows PowerShell."
                      : "Extract the complete Studio folder to a local drive. Check that Windows PowerShell is available.";
        if (Portable && code == 5)
            return uk ? @"Перевір порт 8191 і журнали в %LOCALAPPDATA%\Simplibator\PortableStudio\logs."
                      : @"Check port 8191 and the logs in %LOCALAPPDATA%\Simplibator\PortableStudio\logs.";
        switch (code)
        {
            case 3: return uk ? @"Перевір наявність Windows PowerShell, Studio і Python у C:\AI-Studio."
                               : @"Check Windows PowerShell and the Studio and Python installation under C:\AI-Studio.";
            case 4: return uk ? "Версії Studio.exe і Studio.ps1 різняться. Установи їх з однієї збірки."
                               : "Studio.exe and Studio.ps1 do not match. Install them from the same build.";
            case 5: return uk ? @"Studio не запустилась. Перевір порт 8190 і журнали в C:\AI-Studio\logs."
                               : @"Studio could not start. Check port 8190 and the logs in C:\AI-Studio\logs.";
            case 6: return uk ? "Запуск триває понад 90 секунд. Перевір стан Studio перед повторною спробою."
                               : "Startup took over 90 seconds. Check Studio before trying again.";
            case 7: return (uk ? "Не вдалося перевірити локальну Studio за адресою "
                                : "Studio did not pass its local checks at ") + Root;
            case 8: return (uk ? "Studio працює. Відкрий у браузері " : "Studio is running. Open in a browser ") + Projects;
            default: return uk ? "Перевір інсталяцію Studio і права доступу на цьому ПК."
                               : "Check the Studio installation and your access to it on this PC.";
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        bool check = args.Length == 1 && args[0] == "--check";
        if (args.Length != 0 && !check) return 2;
        int code;
        try
        {
            code = ValidateInstall();
            if (code == 0 && !SelfTest()) code = 10;
            if (check) return code;
            if (code == 0) code = StartLocal();
            if (code == 0 && !OpenProjects()) code = 8;
        }
        catch (Exception) { code = 9; }
        if (!check && code != 0)
            MessageBox.Show(ErrorMessage(code), "Simplibator Studio", MessageBoxButtons.OK, MessageBoxIcon.Error);
        return code;
    }
}
