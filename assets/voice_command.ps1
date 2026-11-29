param([string]$WaveFile = "")

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
Add-Type -AssemblyName System.Speech

$utf8 = New-Object System.Text.UTF8Encoding $false
$out = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), $utf8)
$out.AutoFlush = $true

function Emit($obj) {
  $out.WriteLine(($obj | ConvertTo-Json -Compress))
}

try {
  $rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine([System.Globalization.CultureInfo]"zh-CN")
  $phrases = [string[]]@(
    "开始专注", "开始专注工作", "开始工作", "专注模式",
    "暂停记录", "暂停", "停止记录",
    "恢复记录", "继续记录", "继续",
    "生成复盘", "生成今日复盘", "今日总结", "写复盘",
    "打开面板", "打开时迹", "打开界面",
    "结束专注", "停止专注",
    "关闭语音", "停止监听", "关掉语音"
  )
  $choices = New-Object System.Speech.Recognition.Choices
  $choices.Add($phrases)
  $builder = New-Object System.Speech.Recognition.GrammarBuilder
  $builder.Append($choices)
  $rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($builder)))
  $rec.InitialSilenceTimeout = [TimeSpan]::FromSeconds(30)
  $rec.BabbleTimeout = [TimeSpan]::FromSeconds(10)
  $rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(600)

  if ($WaveFile -ne "") {
    $rec.SetInputToWaveFile($WaveFile)
    while ($true) {
      try {
        $r = $rec.Recognize()
      } catch {
        break
      }
      if (-not $r) { break }
      Emit @{type="result"; text=$r.Text; confidence=[math]::Round($r.Confidence, 3)}
    }
    Emit @{type="done"}
    $rec.Dispose()
    exit 0
  }

  $rec.SetInputToDefaultAudioDevice()
  Emit @{type="ready"}
  while ($true) {
    try {
      $r = $rec.Recognize()
      if ($r) {
        Emit @{type="result"; text=$r.Text; confidence=[math]::Round($r.Confidence, 3)}
      }
    } catch {
      Emit @{type="listen"; message=$_.Exception.Message}
      Start-Sleep -Milliseconds 250
    }
  }
} catch {
  Emit @{type="error"; message=$_.Exception.Message}
  exit 1
}