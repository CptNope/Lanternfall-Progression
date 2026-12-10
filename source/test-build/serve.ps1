# Lanternfall test build: serves the game with the generated art and audio on http://localhost (this PC only).
# Art comes straight from ..\batch\assets and audio from ..\..\audio\lanternfall\picked, so new picks show up
# on the next page reload. Nothing here touches the game's repo. Close the window to stop it.
# Hand-fixed pictures from the art editor (/editor.html) are kept apart in ..\batch\edits and served in place of
# the generated ones, so a re-run of the ComfyUI batch never overwrites them.
param([string]$Page = '')
$ErrorActionPreference = 'Stop'
$here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$game   = [IO.Path]::GetFullPath((Join-Path $here 'lanternfall-test.html'))
$assets = [IO.Path]::GetFullPath((Join-Path $here '..\batch\assets')) + '\'
$audio  = [IO.Path]::GetFullPath((Join-Path $here '..\..\audio\lanternfall\picked')) + '\'
$edits  = [IO.Path]::GetFullPath((Join-Path $here '..\batch\edits')) + '\'
$editor = [IO.Path]::GetFullPath((Join-Path $here 'editor.html'))
$types  = @{ '.html' = 'text/html; charset=utf-8'; '.png' = 'image/png'; '.webp' = 'image/webp'; '.mp3' = 'audio/mpeg'; '.json' = 'application/json'; '.js' = 'application/javascript; charset=utf-8' }
# a fresh key each run: only the editor page this server hands out can save or revert
$token  = [Guid]::NewGuid().ToString('N')

# an asset path, or $null if it would leave its folder or isn't a picture or animation file
function Resolve-Under([string]$root, [string]$rel) {
  if ($rel -notmatch '^[A-Za-z0-9_./ -]+\.(png|webp|json)$') { return $null }
  $f = [IO.Path]::GetFullPath((Join-Path $root $rel))
  if ($f.StartsWith($root)) { return $f } else { return $null }
}
function Get-Edits {
  if (-not (Test-Path -LiteralPath $edits)) { return '[]' }
  $list = @(Get-ChildItem -LiteralPath $edits -Recurse -File | ForEach-Object { $_.FullName.Substring($edits.Length).Replace('\', '/') })
  if ($list.Count -eq 0) { return '[]' }
  return (ConvertTo-Json -InputObject $list -Compress)
}

# The list of art and sound that exists right now, so the game only asks for files that are there.
function Get-ArtIndex {
  $files = @(); $anims = [ordered]@{}; $sounds = @()
  if (Test-Path -LiteralPath $assets) {
    $files = @(Get-ChildItem -LiteralPath $assets -Recurse -File -Filter *.png | ForEach-Object { $_.FullName.Substring($assets.Length).Replace('\', '/') })
    $set = New-Object 'System.Collections.Generic.HashSet[string]'; foreach ($f in $files) { [void]$set.Add($f) }
    # animation strips: old name-anim.json first, then anim\<id>.json, newest version last so it wins
    $strips = Get-ChildItem -LiteralPath $assets -Recurse -File -Filter *.json |
      Where-Object { $_.FullName -match '[\\/]anim[\\/]' -or $_.Name -like '*-anim.json' } |
      Sort-Object @{ Expression = { if ($_.FullName -match '[\\/]anim[\\/]') { 1 } else { 0 } } }, Name
    foreach ($j in $strips) {
      $rel = $j.FullName.Substring($assets.Length).Replace('\', '/')
      $png = $rel -replace '\.json$', '.png'
      if (-not $set.Contains($png)) { continue }
      $cat = @{ monsters = 'mon'; props = 'prop'; deep = 'deep' }[$rel.Split('/')[1]]
      if (-not $cat) { continue }
      $name = [IO.Path]::GetFileNameWithoutExtension($j.Name) -replace '-anim$', '' -replace '_v\d+$', ''
      $frames = 3
      $jf = $j.FullName; $ej = Join-Path $edits $rel; if (Test-Path -LiteralPath $ej) { $jf = $ej }
      try { $d = Get-Content -LiteralPath $jf -Raw | ConvertFrom-Json; if ($d.frames) { $frames = [int]$d.frames } } catch { }
      $anims["${cat}_$name"] = [ordered]@{ file = $png; frames = $frames }
    }
  }
  if (Test-Path -LiteralPath $audio) { $sounds = @(Get-ChildItem -LiteralPath $audio -File -Filter *.mp3 | ForEach-Object { $_.BaseName }) }
  'window.ART_INDEX = ' + ([ordered]@{ files = $files; anims = $anims; audio = $sounds } | ConvertTo-Json -Depth 6 -Compress) + ';'
}

$listener = $null; $port = 0
foreach ($p in 8765..8775) {
  try { $l = New-Object Net.HttpListener; $l.Prefixes.Add("http://localhost:$p/"); $l.Start(); $listener = $l; $port = $p; break } catch { }
}
if (-not $listener) { Write-Host 'Could not open a local port (8765-8775). Is another copy already running?'; exit 1 }
$url = "http://localhost:$port/"
$ix = Get-ArtIndex
Write-Host ''
Write-Host "  Lanternfall test build is running at $url"
$nSounds = if (Test-Path -LiteralPath $audio) { @(Get-ChildItem -LiteralPath $audio -File -Filter *.mp3).Count } else { 0 }
Write-Host "  Art pack: $(([regex]::Matches($ix, '\.png"')).Count) pictures and $nSounds music/sound files."
Write-Host '  F8 in the game switches between the new art and the original vector art.'
Write-Host '  Saves here are separate from the itch.io / GitHub copies. Close this window to stop.'
Write-Host ''
Write-Host "  Art editor: ${url}editor.html (fixes are saved to batch\edits)"
Write-Host ''
Start-Process ($url + $Page)

while ($listener.IsListening) {
  $ctx = $listener.GetContext(); $res = $ctx.Response
  try {
    $res.AddHeader('Cache-Control', 'no-store')
    $path = [Uri]::UnescapeDataString($ctx.Request.Url.AbsolutePath)
    $bytes = $null; $type = $null
    $method = $ctx.Request.HttpMethod
    if ($path -eq '/favicon.ico') { $res.StatusCode = 204 }
    elseif ($path.StartsWith('/edit/')) {
      # save (PUT) or revert (DELETE) one hand-fixed file; needs the editor's key
      $dest = Resolve-Under $edits $path.Substring(6)
      if (-not $dest -or $ctx.Request.Headers['X-Edit-Token'] -ne $token) { $res.StatusCode = 403 }
      elseif ($method -eq 'PUT') {
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
        $ms = New-Object IO.MemoryStream; $ctx.Request.InputStream.CopyTo($ms)
        if ($ms.Length -gt 0 -and $ms.Length -lt 64MB) { [IO.File]::WriteAllBytes($dest, $ms.ToArray()); $res.StatusCode = 204 } else { $res.StatusCode = 400 }
      }
      elseif ($method -eq 'DELETE') { if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Force }; $res.StatusCode = 204 }
      else { $res.StatusCode = 405 }
    }
    elseif ($path -eq '/edits.json') { $bytes = [Text.Encoding]::UTF8.GetBytes((Get-Edits)); $type = $types['.json'] }
    elseif ($path -eq '/editor.html') {
      if (Test-Path -LiteralPath $editor) { $bytes = [Text.Encoding]::UTF8.GetBytes(([IO.File]::ReadAllText($editor)).Replace('__EDIT_TOKEN__', $token)); $type = $types['.html'] }
    }
    elseif ($path -eq '/art-index.js') { $bytes = [Text.Encoding]::UTF8.GetBytes((Get-ArtIndex)); $type = $types['.js'] }
    else {
      $file = $null
      if ($path -eq '/' -or $path -eq '/index.html') { $file = $game }
      elseif ($path.StartsWith('/assets/')) {
        # a hand-fixed copy wins over the generated one; ?orig asks for the generated one
        $rel = $path.Substring(8); $e = Resolve-Under $edits $rel
        if ($e -and -not $ctx.Request.Url.Query.Contains('orig') -and (Test-Path -LiteralPath $e -PathType Leaf)) { $file = $e }
        else { $file = [IO.Path]::GetFullPath((Join-Path $assets $rel)); if (-not $file.StartsWith($assets)) { $file = $null } }
      }
      elseif ($path.StartsWith('/audio/')) { $file = [IO.Path]::GetFullPath((Join-Path $audio $path.Substring(7))); if (-not $file.StartsWith($audio)) { $file = $null } }
      if ($file -and (Test-Path -LiteralPath $file -PathType Leaf)) { $bytes = [IO.File]::ReadAllBytes($file); $type = $types[[IO.Path]::GetExtension($file).ToLower()] }
    }
    if ($res.StatusCode -ne 200) { }
    elseif ($bytes) { if ($type) { $res.ContentType = $type }; $res.ContentLength64 = $bytes.Length; $res.OutputStream.Write($bytes, 0, $bytes.Length) }
    else { $res.StatusCode = 404 }
  } catch { try { $res.StatusCode = 500 } catch { } }
  finally { try { $res.Close() } catch { } }
}
