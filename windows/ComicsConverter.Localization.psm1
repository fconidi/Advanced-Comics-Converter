#Requires -Version 5.1
Set-StrictMode -Version 2.0
$Script:Translations = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'locales.json'), [Text.Encoding]::UTF8) | ConvertFrom-Json

function Get-AccLanguage {
    param([string]$Language = 'Auto')
    if ([string]::IsNullOrWhiteSpace($Language) -or $Language -eq 'Auto') {
        $Language = ''
        # A user's display-language override takes precedence over process culture.
        if (Get-Command Get-WinUILanguageOverride -ErrorAction SilentlyContinue) {
            try {
                $override = Get-WinUILanguageOverride -ErrorAction Stop
                if ($override) { $Language = $override.Name }
            } catch { $Language = '' }
        }
        if (-not $Language) {
            try { $Language = (Get-UICulture -ErrorAction Stop).Name }
            catch { $Language = 'en' }
        }
    }
    $code = ($Language.Trim().Replace('_', '-').Split('-')[0]).ToLowerInvariant()
    if ($code -in @('en','it','es','de','fr')) { return $code }
    return 'en'
}

function Get-AccTranslations {
    param([string]$Language = 'Auto')
    $code = Get-AccLanguage -Language $Language
    $texts = @{}
    foreach ($property in $Script:Translations.en.PSObject.Properties) { $texts[$property.Name] = $property.Value }
    foreach ($property in $Script:Translations.$code.PSObject.Properties) { $texts[$property.Name] = $property.Value }
    return $texts
}

function Get-AccResultMessage {
    param($Result, [hashtable]$Texts)
    switch ($Result.Status) {
        'SUCCESS' { return $Texts.ConvertedPages -f $Result.Pages }
        'SKIP' { return $Texts.VerifiedPages -f $Result.Pages }
        default { return $Result.Message }
    }
}

Export-ModuleMember -Function Get-AccLanguage, Get-AccTranslations, Get-AccResultMessage
