# Local read-only snapshot. No directory, token or other argument is accepted.
[CmdletBinding()]
param([switch] $Json)

$ErrorActionPreference = 'Stop'
$product = 'ChatGPT'
$exe = Join-Path $PSScriptRoot 'LocalFolderBridge-Tunnel.exe'
$reason = 'not_running'
$client = $null
$peer = $null
try {
    $session = [System.Diagnostics.Process]::GetCurrentProcess().SessionId
    if (-not ([Diagnostics.Process]::GetProcessesByName([IO.Path]::GetFileNameWithoutExtension($exe)) |
              Where-Object { $_.SessionId -eq $session })) { throw 'Not running' }
    $reason = 'client_unavailable'
    if (-not ('LocalFolderBridge.Public.PeerV1' -as [type])) {
        Add-Type -TypeDefinition @"
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
namespace LocalFolderBridge.Public {
    public static class PeerV1 {
        [DllImport("kernel32.dll", SetLastError=true)]
        public static extern bool GetNamedPipeServerProcessId(SafePipeHandle pipe, out uint id);
    }
}
"@
    }
    $client = [IO.Pipes.NamedPipeClientStream]::new(
        '.', "LocalFolderBridge.Public.$product.v1.$session", [IO.Pipes.PipeDirection]::In,
        [IO.Pipes.PipeOptions]::Asynchronous, [Security.Principal.TokenImpersonationLevel]::Anonymous)
    $reason = 'no_response'
    $client.Connect(1000)
    $reason = 'unverified_peer'
    [uint32]$peerId = 0
    if (-not [LocalFolderBridge.Public.PeerV1]::GetNamedPipeServerProcessId($client.SafePipeHandle, [ref] $peerId)) {
        throw 'No peer'
    }
    $peer = [System.Diagnostics.Process]::GetProcessById($peerId)
    if ($peer.SessionId -ne $session -or
        -not [string]::Equals($peer.MainModule.FileName, $exe, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Wrong peer'
    }
    $reason = 'invalid_response'
    $buffer = [byte[]]::new(32768)
    $read = $client.ReadAsync($buffer, 0, $buffer.Length)
    if (-not $read.Wait(1000) -or $read.Result -lt 2 -or $buffer[$read.Result-1] -ne 10) {
        throw 'No complete snapshot'
    }
    $value = [Text.Encoding]::ASCII.GetString($buffer,0,$read.Result) | ConvertFrom-Json
    if ($value.protocol -ne 1 -or $value.product -cne $product -or $peer.HasExited -or
        $value.state -notin @('connected','disconnected','stopping','connecting','paused','unknown') -or
        [Math]::Abs([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() - [long]$value.sampled_ms) -gt 3000) {
        throw 'Invalid snapshot'
    }
} catch {
    $value = [pscustomobject]@{ product = $product; state = 'unknown'; reason = $reason }
} finally {
    if ($null -ne $client) { $client.Dispose() }
    if ($null -ne $peer) { $peer.Dispose() }
}
if ($Json) { $value | ConvertTo-Json -Depth 6 -Compress } else { $value }
