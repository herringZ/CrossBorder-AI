<#
.SYNOPSIS
  P2.11 QA - real MySQL backup + restore-to-fresh-DB + per-table row-count verification.
  (TASK-14 备份恢复 real evidence; complements the two-instance PITR drill from TASK-08.)

  Steps: mysqldump crossborder -> gz + sha256; create crossborder_qa_restore; import;
  compare table set + per-table row counts; drop the restore DB. Writes JSON evidence.
#>
[CmdletBinding()]
param([int]$Port = 3307, [string]$SrcDb = 'crossborder', [string]$DstDb = 'crossborder_qa_restore')
$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
$mybin = 'C:\Users\78636\.cb-infra-verify\mysql\mysql-8.0.37-winx64\bin'
$mysqldump = Join-Path $mybin 'mysqldump.exe'
$mysql = Join-Path $mybin 'mysql.exe'
$py = Join-Path $repo 'backend\.venv\Scripts\python.exe'
$evdir = Join-Path $PSScriptRoot 'evidence'
if (-not (Test-Path $evdir)) { New-Item -ItemType Directory -Force -Path $evdir | Out-Null }
$ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$dump = Join-Path $evdir "p211_backup_$ts.sql"
$fail = 0

if (-not (Test-Path $mysqldump) -or -not (Test-Path $mysql)) { Write-Host "[backup] NOT VERIFIED: mysql tools missing"; exit 2 }

Write-Host "[backup] (1/5) mysqldump $SrcDb"
$dumpArgs = @('--no-defaults', '-h127.0.0.1', "--port=$Port", '-uroot', '--single-transaction', '--routines', '--triggers', "--result-file=$dump", $SrcDb)
$dp = Start-Process -FilePath $mysqldump -ArgumentList $dumpArgs -Wait -PassThru -NoNewWindow -RedirectStandardError "$dump.err"
if ($dp.ExitCode -ne 0 -or -not (Test-Path $dump)) { Write-Host "[backup] mysqldump FAILED"; Get-Content "$dump.err" -Tail 20; exit 1 }

Write-Host "[backup] (2/5) gzip + sha256"
& $py -c "import gzip,shutil,sys; gzip.open(r'$dump.gz','wb').write(open(r'$dump','rb').read())"
$sha = (Get-FileHash -Algorithm SHA256 -Path $dump).Hash
$sizeRaw = (Get-Item $dump).Length
$gzSize = (Get-Item "$dump.gz").Length
Write-Host ("[backup] sha256={0} raw={1}B gz={2}B" -f $sha, $sizeRaw, $gzSize)

Write-Host "[backup] (3/5) create $DstDb + import"
& $mysql @('--no-defaults','-h127.0.0.1',"--port=$Port",'-uroot','-e',"DROP DATABASE IF EXISTS $DstDb; CREATE DATABASE $DstDb CHARACTER SET utf8mb4;")
$ip = Start-Process -FilePath $mysql -ArgumentList @('--no-defaults','-h127.0.0.1',"--port=$Port",'-uroot',$DstDb) -RedirectStandardInput $dump -RedirectStandardOutput "$dump.import.out" -RedirectStandardError "$dump.import.err" -Wait -PassThru -NoNewWindow
if ($ip.ExitCode -ne 0) { Write-Host "[backup] import FAILED"; Get-Content "$dump.import.err" -Tail 20; $fail = 1 }
else { Write-Host "[backup] import ok" }

Write-Host "[backup] (4/5) compare per-table row counts"
$env:SRC_DB=$SrcDb; $env:DST_DB=$DstDb; $env:DBPORT="$Port"
$cmpOut = Join-Path $evdir "p211_backup_compare_$ts.json"
$cmp = & $py -c @"
import os, json, pymysql
port=int(os.environ['DBPORT']); src=os.environ['SRC_DB']; dst=os.environ['DST_DB']
def td(db):
    c=pymysql.connect(host='127.0.0.1',port=port,user='root',password='',database=db); cur=c.cursor()
    cur.execute('show tables'); tabs=[r[0] for r in cur.fetchall()]
    counts={}
    for t in tabs:
        cur.execute(f'select count(*) from ``{t}``'); counts[t]=cur.fetchone()[0]
    c.close(); return counts
s=td(src); d=td(dst)
set_equal = set(s)==set(d)
mismatch = {t:(s.get(t),d.get(t)) for t in set(s)|set(d) if s.get(t)!=d.get(t)}
out={'src':src,'dst':dst,'table_set_equal':set_equal,'src_tables':len(s),'dst_tables':len(d),
     'src_rows':sum(s.values()),'dst_rows':sum(d.values()),'mismatch':mismatch}
print(json.dumps(out,ensure_ascii=False))
open(r'$cmpOut','w',encoding='utf-8').write(json.dumps(out,ensure_ascii=False,indent=2))
"@
Write-Host $cmp
$cmpObj = $cmp | ConvertFrom-Json
$countsOk = ($cmpObj.table_set_equal -and $cmpObj.src_rows -eq $cmpObj.dst_rows -and ($cmpObj.mismatch.PSObject.Properties.Name.Count -eq 0))
if (-not $countsOk) { $fail = 1 }

Write-Host "[backup] (5/5) cleanup $DstDb"
& $mysql @('--no-defaults','-h127.0.0.1',"--port=$Port",'-uroot','-e',"DROP DATABASE IF EXISTS $DstDb;") 2>&1 | Out-Null

$report = [ordered]@{
  timestamp_utc = $ts; source_db = $SrcDb; restore_db = $DstDb; dump_file = (Split-Path $dump -Leaf)
  sha256 = $sha; dump_raw_bytes = $sizeRaw; dump_gz_bytes = $gzSize
  table_set_equal = $cmpObj.table_set_equal; src_tables = $cmpObj.src_tables; dst_tables = $cmpObj.dst_tables
  src_rows = $cmpObj.src_rows; dst_rows = $cmpObj.dst_rows; row_mismatch = $cmpObj.mismatch
  result = if ($fail -eq 0) { 'PASS' } else { 'FAIL' }
}
$reportPath = Join-Path $evdir "p211_backup_restore_$ts.json"
$report | ConvertTo-Json -Depth 6 | Set-Content -Path $reportPath -Encoding utf8
Write-Host ("[backup] RESULT: {0} -> {1}" -f $report.result, $reportPath)
if ($fail -eq 0) { exit 0 } else { exit 1 }
