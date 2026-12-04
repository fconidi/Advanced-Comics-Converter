#Requires -Version 5.1
param([string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot))
$ErrorActionPreference = 'Stop'
$script:Assertions = 0
function Assert-Equal($Actual, $Expected, [string]$Message) {
    $script:Assertions++
    if ($Actual -cne $Expected) { throw "$Message : expected '$Expected', got '$Actual'" }
}
$module = Import-Module (Join-Path $ProjectRoot 'ComicsConverter.Localization.psm1') -Force -PassThru
foreach ($case in @(@('en-US','en'), @('it-IT','it'), @('es-MX','es'), @('de-AT','de'), @('fr-CA','fr'), @('IT','it'), @('it_IT','it'), @('ja-JP','en'), @('invalid','en'))) {
    Assert-Equal (Get-AccLanguage -Language $case[0]) $case[1] 'Language mapping and English fallback'
}
# Simulate the OS boundary, without changing Windows account settings.
& $module { function script:Get-WinUILanguageOverride { [Globalization.CultureInfo]::GetCultureInfo('it-IT') } }
Assert-Equal (Get-AccLanguage) 'it' 'Automatic detection uses the Windows UI override'
Assert-Equal (Get-AccLanguage -Language 'de') 'de' 'Explicit language wins over Windows preferences'
& $module { function script:Get-WinUILanguageOverride { $null }; function script:Get-UICulture { [Globalization.CultureInfo]::GetCultureInfo('es-MX') } }
Assert-Equal (Get-AccLanguage) 'es' 'No override uses the current UI culture'
& $module { function script:Get-UICulture { [Globalization.CultureInfo]::GetCultureInfo('ja-JP') } }
Assert-Equal (Get-AccLanguage) 'en' 'Unsupported OS language uses English'
& $module { function script:Get-WinUILanguageOverride { throw 'Unavailable' }; function script:Get-UICulture { throw 'Unavailable' } }
Assert-Equal (Get-AccLanguage) 'en' 'Unavailable OS settings use English'
$english = Get-AccTranslations -Language en
foreach ($language in @('en','it','es','de','fr')) {
    $texts = Get-AccTranslations -Language $language
    Assert-Equal $texts.Count $english.Count "Complete $language dictionary"
    foreach ($key in $english.Keys) {
        if ([string]::IsNullOrWhiteSpace($texts[$key])) { throw "Empty $language translation: $key" }
        $arguments = @(11,22,33,44,55,66)
        # Formatting every entry catches escaped braces and misplaced placeholders.
        [void]([string]::Format($texts[$key], $arguments))
        Assert-Equal (([regex]::Matches($texts[$key], '\{\d+\}') | ForEach-Object Value | Sort-Object) -join ',') (([regex]::Matches($english[$key], '\{\d+\}') | ForEach-Object Value | Sort-Object) -join ',') "Placeholders in $language/$key"
    }
}
Assert-Equal ((Get-AccTranslations -Language fr).Convert) '&Convertir' 'French button text'
Assert-Equal ((Get-AccTranslations -Language it).Converted) 'Convertito' 'Italian result status'
Assert-Equal ((Get-AccTranslations -Language de).OutputLabel) 'Zielordner' 'German destination label'
Assert-Equal ((Get-AccTranslations -Language es).Cancel) 'Ca&ncelar' 'Spanish cancel button'
Assert-Equal ((Get-AccTranslations -Language 'ja-JP').Convert) '&Convert' 'Unsupported translation request uses English'
Assert-Equal (Get-AccResultMessage -Result @{Status='SUCCESS'; Pages=12} -Texts (Get-AccTranslations -Language it)) 'Convertite e verificate 12 pagine' 'Italian conversion details'
Assert-Equal (Get-AccResultMessage -Result @{Status='SKIP'; Pages=2} -Texts (Get-AccTranslations -Language fr)) 'PDF existant vérifié : 2 pages' 'French skipped PDF details'
Assert-Equal (Get-AccResultMessage -Result @{Status='FAIL'; Message='Invalid image: page2.png'} -Texts $english) 'Invalid image: page2.png' 'Technical error details are preserved'
Write-Host "PASS: $script:Assertions localization assertions" -ForegroundColor Green
