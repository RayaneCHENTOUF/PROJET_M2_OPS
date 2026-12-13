<#
.SYNOPSIS
    Un passage complet du pipeline de La Gazette, sans Airflow.

.DESCRIPTION
    Pour les machines qui ne peuvent pas laisser Docker allume en continu.
    Demarre seulement MySQL, lance les etapes du DAG "collecte" dans le meme
    ordre, puis arrete MySQL. Chaque etape tourne dans l'image Docker
    d'Airflow (memes dependances qu'en production, modele d'embedding compris),
    sans demarrer Airflow lui-meme. A lancer matin et soir : les flux RSS gardent
    assez d'historique, et le regroupement se base sur la date de publication.

        collecter -> traiter -> controler -> deployer -> regrouper -> rapport

    Les donnees vont dans la meme base MySQL que celle d'Airflow.
    Le journal du passage est ecrit dans data\logs\.

.PARAMETER GarderMySQL
    Ne pas arreter MySQL a la fin (pour consulter la base ensuite).

.PARAMETER MemeSiAirflowTourne
    Lancer le passage meme si le conteneur Airflow est demarre
    (deconseille : deux passages en parallele).

.EXAMPLE
    .\scripts\passage.ps1
.EXAMPLE
    .\scripts\passage.ps1 -GarderMySQL
#>
param(
    [switch]$GarderMySQL,
    [switch]$MemeSiAirflowTourne
)

$ErrorActionPreference = "Continue"
$racine = Split-Path -Parent $PSScriptRoot
Set-Location $racine

# --- Airflow deja demarre : il fait deja le travail toutes les 30 minutes.
$airflow = docker ps --filter "name=gazette-airflow" --filter "status=running" --format "{{.Names}}"
if ($airflow -and -not $MemeSiAirflowTourne) {
    Write-Host "Airflow tourne deja (conteneur gazette-airflow) : il lance ce pipeline toutes les 30 minutes." -ForegroundColor Yellow
    Write-Host "Rien a faire. Pour forcer un passage quand meme : .\scripts\passage.ps1 -MemeSiAirflowTourne"
    exit 0
}

# --- Journal du passage
$dossierLogs = Join-Path $racine "data\logs"
New-Item -ItemType Directory -Force $dossierLogs | Out-Null
$journal = Join-Path $dossierLogs ("passage-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmm"))
Start-Transcript -Path $journal | Out-Null

$debut = Get-Date
Write-Host "=== Passage du $($debut.ToString('dd/MM/yyyy HH:mm')) ===" -ForegroundColor Cyan

# --- MySQL
Write-Host "`n[MySQL] demarrage..."
docker compose up -d mysql 2>&1 | Out-Null
$pret = $false
for ($i = 0; $i -lt 40; $i++) {
    $etat = docker inspect -f "{{.State.Health.Status}}" gazette-mysql 2>$null
    if ($etat -eq "healthy") { $pret = $true; break }
    Start-Sleep -Seconds 3
}
if (-not $pret) {
    Write-Host "[MySQL] pas pret apres 2 minutes : passage annule. Docker Desktop est-il lance ?" -ForegroundColor Red
    Stop-Transcript | Out-Null
    exit 1
}
Write-Host "[MySQL] pret."

# --- Etapes, dans l'ordre du DAG.
# Bloquante : si elle echoue, les etapes de regroupement sont sautees
# (rapport s'execute toujours, comme dans Airflow).
$etapes = @(
    @{ Nom = "collecter"; Commande = @("-m", "collect", "tout");       Bloquante = $true  },
    @{ Nom = "traiter";   Commande = @("-m", "qualite", "traiter");    Bloquante = $true  },
    @{ Nom = "controler"; Commande = @("-m", "qualite", "controler");  Bloquante = $false },
    @{ Nom = "deployer";  Commande = @("-m", "mlops", "deployer");     Bloquante = $true  },
    @{ Nom = "regrouper"; Commande = @("-m", "mlops", "cluster");      Bloquante = $true  },
    @{ Nom = "rapport";   Commande = @("-m", "qualite", "rapport");    Bloquante = $false; Toujours = $true }
)

$bilan = @()
$arret = $false
foreach ($etape in $etapes) {
    if ($arret -and -not $etape.Toujours) {
        $bilan += [pscustomobject]@{ Etape = $etape.Nom; Resultat = "sautee" }
        continue
    }
    Write-Host "`n[$($etape.Nom)] python $($etape.Commande -join ' ')" -ForegroundColor Cyan
    # Conteneur ephemere de l'image Airflow : --no-deps evite de demarrer la
    # base interne d'Airflow, DATABASE_URL (docker-compose.yml) vise MySQL.
    # 2>&1 + conversion en texte : PowerShell 5.1 presente sinon chaque ligne
    # ecrite sur stderr (avertissements, logs) comme une erreur NativeCommandError.
    & docker compose run --rm --no-deps -T -w /opt/gazette --entrypoint python airflow @($etape.Commande) 2>&1 |
        ForEach-Object { "$_" }
    $code = $LASTEXITCODE
    if ($code -eq 0) {
        $bilan += [pscustomobject]@{ Etape = $etape.Nom; Resultat = "ok" }
    } else {
        $bilan += [pscustomobject]@{ Etape = $etape.Nom; Resultat = "echec (code $code)" }
        if ($etape.Bloquante) { $arret = $true }
    }
}

# --- MySQL
if ($GarderMySQL) {
    Write-Host "`n[MySQL] laisse demarre (-GarderMySQL). Pour l'arreter : docker compose stop mysql"
} else {
    docker compose stop mysql 2>&1 | Out-Null
    Write-Host "`n[MySQL] arrete."
}

$duree = [int]((Get-Date) - $debut).TotalSeconds
Write-Host "`n=== Bilan ($duree s) ===" -ForegroundColor Cyan
$bilan | Format-Table -AutoSize | Out-String | Write-Host
Write-Host "Journal : $journal"
Stop-Transcript | Out-Null

if ($bilan | Where-Object { $_.Resultat -ne "ok" -and $_.Etape -ne "controler" }) { exit 1 }
exit 0
