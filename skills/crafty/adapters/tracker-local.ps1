#Requires -Version 7
# Usage: dot-sourced by lib.ps1 from adapters/. Exit codes: none here (its verbs exit through lib.ps1).
# tracker-local: the built-in trackers command (tracker.commands CLI lines) and none (a local store); always loaded.
# Sections: L5 tracker
# ---- tracker: command and none
# a tracker capability of the configured type (docs/reference/adapters.md caps); callers take the fallback when it is off
function __TrCan([string]$Cap) { Test-KitCap 'tracker' $__trType $Cap }
# own tasks only (owner 2026-12-02): a selection nobody narrowed (no task id, list, person or "all") holds only the tracker login
# user's tasks; tracker.mineOnly false = everyone's. The login user = the tracker CLI's own auth (verb owner, no name: every id and
# name it goes by), else Get-TrackerOwner (trackers without a login: tracker.owner, the OS full name); never a name in code
$script:__trMe = $null
function Get-TrackerMe {
  if ($null -eq $script:__trMe) { $m = @(if (-not $__trDry -and $__trType -ne 'command') { try { __TrA 'owner' @{ all = $true } } catch { Write-Warning "tracker: the login user was not read ($($_.Exception.Message)): tracker.owner decides" } })
    if (-not @($m | Where-Object { "$_".Trim() }).Count) { $m = @(Get-TrackerOwner) }
    $script:__trMe = @($m | ForEach-Object { "$_".Trim() } | Where-Object { $_ } | Select-Object -Unique) }
  $script:__trMe
}
function Test-TrackerMineOnly { $v = Get-KitSetting 'tracker.mineOnly' $null; if ($null -eq $v -or "$v" -eq '') { $__trType -ne 'none' } else { "$v" -ne 'False' } }   # unset on none (a local store, no logins): off
# $Assignees: list rows ({ id, username }) or a task's names; $Who: Get-TrackerMe, or a named person's ids
function Test-TrackerAssigned($Assignees, [string[]]$Who = @(Get-TrackerMe)) {
  $w = @($Who | ForEach-Object { "$_".ToLower() }); [bool]@(@($Assignees) | ForEach-Object { if ($_ -is [string]) { $_ } elseif ($_) { $_.id; $_.username } } | Where-Object { $_ -and "$_".ToLower() -in $w }).Count
}
# a named person's ids: the name, plus the adapter's id for it (an adapter that answers an unknown name with the login user: dropped)
function Get-TrackerPerson([string]$Name) { if ($Name -in @(Get-TrackerMe)) { return Get-TrackerMe }; $Name; @(try { __TrA 'owner' @{ name = $Name } } catch { }) | Where-Object { $_ -and "$_" -notin @(Get-TrackerMe) } }
# the rows of a selection nobody narrowed: the login user's; -All, tracker.mineOnly false: every row; -Person <name>: that person's
function Select-TrackerMine($Rows, [switch]$All, [string]$Person) {
  if ($All -or (-not $Person -and -not (Test-TrackerMineOnly))) { return $Rows }
  $who = @(if ($Person) { Get-TrackerPerson $Person } else { Get-TrackerMe }) | Where-Object { $_ }
  if (-not $who.Count) { Write-Warning "tracker: the login user is unknown (tracker.owner in kit.local.json): no task counts as yours; 'all' lists everyone's"; return }
  @($Rows | Where-Object { Test-TrackerAssigned $_.assignees $who })
}
# adapter:tracker/command: tracker.commands.<verb> = a CLI line, {placeholders} = $a keys; prints the kit's JSON
Register-KitAdapter 'tracker' 'command' @{ 'caps' = { $c = Get-KitSetting 'tracker.commands' $null; $h = @{}
    foreach ($p in @(@('checklist', 'checklist'), @('statuses', 'statuses'), @('commentEdit', 'comment-edit'), @('commentDelete', 'comment-delete'), @('move', 'move'), @('attach', 'attach'), @('labels', 'labels'))) { $h[$p[0]] = [bool](Get-KitMember $c $p[1]) }
    $h }
  '*' = { param($a, $v)
    $c = Get-KitSetting 'tracker.commands' $null; if ($v -in 'url', 'owner' -and -not (Get-KitMember $c $v)) { return $(if ($v -eq 'url') { $a.id } else { $a.name }) }
    if ($__trDry) { Write-Host "DRYRUN: tracker command $v $(__TrShort ($a | ConvertTo-Json -Compress))"; return }
    Invoke-KitCommand 'tracker' $c $v $a } }
# adapter:tracker/none: local store (.state/tracker-none) + log
Register-KitAdapter 'tracker' 'none' @{
  'url' = { param($a) Join-Path $__trNoneDir "$($a.id -replace '[^\w.-]', '_').json" }
  'view' = { param($a)
    $o = __TrNone $a.id 'view' $null; if (-not $o) { return }
    Add-KitTags (__TrTask $o.id $o.name $o.status (Get-TrackerUrl $o.id) $o.parent @($o.assignees) $o.list @(__TrNoneAll | Where-Object { $_.parent -eq $a.id } | ForEach-Object { Add-KitTags (__TrSub $_.id $_.name $_.status (Get-TrackerUrl $_.id)) @($_.tags) }) $o.description) @($o.tags)
  }
  'status' = { param($a) $null = __TrNone $a.id "status $($a.status)" { param($o) $o.status = $a.status }; "status of $($a.id): $($a.status) (tracker none)" }
  'comment' = { param($a) $null = __TrNone $a.id "comment $($a.text)" { param($o) __TrNoneNote $o $a.text }; "commented on $($a.id) (tracker none)" }
  'comments' = { param($a) @((__TrNone $a.id 'comments' $null).comments) }
  'comment-edit' = { param($a) $null = __TrNone $a.id "comment-edit $($a.comment)" { param($o) foreach ($c in @($o.comments)) { if ($c.id -eq $a.comment) { $c.text = $a.text } } }; "edited comment $($a.comment) on $($a.id) (tracker none)" }
  'comment-delete' = { param($a) $null = __TrNone $a.id "comment-delete $($a.comment)" { param($o) $o.comments = @($o.comments | Where-Object { $_.id -ne $a.comment }) }; "deleted comment $($a.comment) on $($a.id) (tracker none)" }
  'create' = { param($a)
    $d = Get-KitPath tracker-none -Create; $n = 1 + @(Get-ChildItem $d -Filter 'LOCAL-*.json' -ErrorAction SilentlyContinue).Count
    while (Test-Path (Join-Path $d "LOCAL-$n.json")) { $n++ }
    $null = __TrNone "LOCAL-$n" "create $($a.name)" { param($o) $o.name = $a.name; $o.status = @($__trStatus.open)[0]; $o.parent = $a.parent; $o.list = $a.list; $o.assignees = @($a.assignee | Where-Object { $_ }); $o.description = $a.description }
    [pscustomobject]@{ id = "LOCAL-$n"; url = Get-TrackerUrl "LOCAL-$n" }
  }
  'describe' = { param($a) $null = __TrNone $a.id 'describe' { param($o) $o.description = $a.text }; "described $($a.id) (tracker none)" }
  'rename' = { param($a) $null = __TrNone $a.id "rename $($a.name)" { param($o) $o.name = $a.name }; "renamed $($a.id) (tracker none)" }
  'labels' = { param($a) $null = __TrNone $a.id "labels +$(@($a.add) -join ',') -$(@($a.remove) -join ',')" { param($o) $o | Add-Member -Force -NotePropertyName tags -NotePropertyValue @(@($o.tags) + @($a.add) | Where-Object { $_ -and $_ -notin @($a.remove) } | Select-Object -Unique) }; "tags of $($a.id) (tracker none)" }
  'move' = { param($a) $null = __TrNone $a.id "move $($a.parent)$($a.list)" { param($o) if ($a.top) { $o.parent = $null } elseif ($a.parent) { $o.parent = $a.parent }; if ($a.list) { $o.list = $a.list } }; "moved $($a.id) (tracker none)" }
  'attach' = { param($a) $null = __TrNone $a.id "attach $($a.file)" { param($o) __TrNoneNote $o "$($a.text) [attachment: $($a.file)]" }; "attached $($a.leaf) to $($a.id) (tracker none)" }
  'list' = { param($a) @(__TrNoneAll | Where-Object { (-not $a.list -or "$($_.list)" -eq $a.list) -and ((Test-TrackerStatus "$($_.status)" $a.logical) -or "$($_.status)" -ieq $a.status) } | ForEach-Object { __TrRow $_.id $_.name $_.status @($_.assignees | ForEach-Object { __TrWho $_ $_ }) }) }
  'owner' = { param($a) $a.name }
  'statuses' = { param($a) }   # no live names: every role uses its default names
}
