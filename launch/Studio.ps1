param([switch]$NoBrowser)
# Run only the checkout containing this launcher.
$ErrorActionPreference = 'Stop'
$homeDir = [IO.Directory]::GetParent($PSScriptRoot).FullName
$server = Join-Path $homeDir 'studio\server.py'
$python = Join-Path $homeDir '.venv\Scripts\python.exe'
$url = 'http://127.0.0.1:8193'
$local = [Environment]::GetFolderPath([Environment+SpecialFolder]::LocalApplicationData)
if (!$local -or $local.StartsWith('\\') -or $homeDir.StartsWith('\\')) {
    throw 'Extract the application to a local folder and check your local profile.'
}
$data = Join-Path $local 'Simplibator\SourceStudio'
$logs = Join-Path $data 'logs'

function Test-PortableStudioReady {
    try {
        $request = [Net.HttpWebRequest]::Create("$url/api/health")
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = 1500
        $request.ReadWriteTimeout = 1500
        $response = $request.GetResponse()
        try {
            if ([int]$response.StatusCode -ne 200 -or $response.ContentLength -lt 1 -or $response.ContentLength -gt 4096) {
                return $false
            }
            $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { return (ConvertFrom-Json -InputObject $reader.ReadToEnd()).app -eq 'local-creative-studio' }
            finally { $reader.Dispose() }
        } finally { $response.Dispose() }
    } catch { return $false }
}

function Assert-PortableLocation([string]$Path) {
    $item = [IO.DirectoryInfo]::new($Path)
    while ($null -ne $item) {
        if ($item.Exists -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'The portable data location must not be redirected.'
        }
        $item = $item.Parent
    }
}

$guard = [Threading.Mutex]::new($false, 'Local\SimplibatorSource8193')
$acquired = $false
try {
    try { $acquired = $guard.WaitOne([TimeSpan]::FromSeconds(40)) }
    catch [Threading.AbandonedMutexException] { $acquired = $true }
    if (!$acquired) { throw 'Another portable Studio launch is in progress.' }
    if (!(Test-PortableStudioReady)) {
        $client = [Net.Sockets.TcpClient]::new()
        try {
            try { $client.Connect('127.0.0.1', 8193) } catch [Net.Sockets.SocketException] {}
            if ($client.Connected) { throw 'Port 8193 is already occupied.' }
        } finally { $client.Dispose() }
        if (!(Test-Path -LiteralPath $server -PathType Leaf) -or !(Test-Path -LiteralPath $python -PathType Leaf)) {
            throw 'Create the Python environment described in README.md first.'
        }
        $env:STUDIO_PORTABLE = '1'
        $env:STUDIO_DATA = Join-Path $data 'Legacy'
        $env:STUDIO_WORKSPACES = Join-Path $data 'Workspaces'
        $env:STUDIO_EXAMPLES = Join-Path $homeDir 'examples'
        $env:STUDIO_HOST = '127.0.0.1'
        $env:STUDIO_PORT = '8193'
        foreach ($folder in @($logs, $env:STUDIO_DATA, $env:STUDIO_WORKSPACES)) {
            Assert-PortableLocation $folder
            [IO.Directory]::CreateDirectory($folder) | Out-Null
        }
        $prefix = Join-Path $logs ('studio-' + [guid]::NewGuid().ToString('N'))
        $process = Start-Process -FilePath $python -ArgumentList "-E -s -B -X utf8 `"$server`"" `
            -WorkingDirectory $homeDir -WindowStyle Hidden -PassThru `
            -RedirectStandardOutput "$prefix.out.log" -RedirectStandardError "$prefix.err.log"
        $deadline = [DateTime]::UtcNow.AddSeconds(35)
        while (!(Test-PortableStudioReady)) {
            $process.Refresh()
            if ($process.HasExited -or [DateTime]::UtcNow -gt $deadline) {
                throw "Portable Studio could not start. Check $prefix.err.log."
            }
            Start-Sleep -Milliseconds 350
        }
    }
} finally {
    if ($acquired) { $guard.ReleaseMutex() }
    $guard.Dispose()
}
if (!$NoBrowser) { Start-Process "$url/projects.html" }
Write-Output "Portable Studio ready at $url/projects.html"
