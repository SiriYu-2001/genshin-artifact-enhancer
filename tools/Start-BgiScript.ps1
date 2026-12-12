param(
    [Parameter(Mandatory=$true)][ValidatePattern('^ArtifactWorkbenchBGI(?:-[A-Za-z0-9_-]+)?$')][string]$Group
)
$ErrorActionPreference='Stop'
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$pipeName='BetterGI.v2.user-'+$sid+'.root'
$pipe=[IO.Pipes.NamedPipeClientStream]::new('.', $pipeName, [IO.Pipes.PipeDirection]::InOut, [IO.Pipes.PipeOptions]::Asynchronous)
try {
    $pipe.Connect(5000)
    $requestId=[Guid]::NewGuid().ToString()
    $request=@{version=2;requestId=$requestId;operation='connection.open';data=@{requestedType=0;arguments=@('BetterGI.exe','--startGroups',$Group)}}
    $payload=[Text.Encoding]::UTF8.GetBytes(($request|ConvertTo-Json -Depth 5 -Compress))
    $header=New-Object byte[] 5
    [Array]::Copy([BitConverter]::GetBytes([uint32]$payload.Length),$header,4);$header[4]=1
    $pipe.Write($header,0,5);$pipe.Write($payload,0,$payload.Length);$pipe.Flush()
    function Read-Exact([int]$count) {
        $buffer=New-Object byte[] $count;$offset=0
        while($offset -lt $count) {
            $pending=$pipe.ReadAsync($buffer,$offset,$count-$offset)
            if(-not $pending.Wait(5000)){throw 'BGI IPC response timed out; request was not repeated'}
            $n=$pending.Result;if($n -le 0){throw 'BGI IPC closed before acknowledgement'};$offset+=$n
        }
        return ,$buffer
    }
    $replyHeader=Read-Exact 5;$length=[BitConverter]::ToUInt32($replyHeader,0)
    if($replyHeader[4] -ne 1 -or $length -gt 1048576){throw 'Invalid BGI IPC frame'}
    $reply=[Text.Encoding]::UTF8.GetString((Read-Exact $length))|ConvertFrom-Json
    if($reply.requestId -ne $requestId -or -not $reply.success){throw ('BGI refused startup: '+$reply.errorMessage)}
    @{accepted=$true;group=$Group;protocol=2;gameInputByCaller=$false}|ConvertTo-Json -Compress
} finally {$pipe.Dispose()}
