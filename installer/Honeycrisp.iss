; Honeycrisp 安装程序（Inno Setup 6.5 或更新版本）
; 一般不用手动编译：python build.py --release 会自动调用 ISCC。
; 手动编译：ISCC /DAppVersion=2.1.0 /DSourceDir=<发布包文件夹> /DOutputDir=<输出文件夹> installer\Honeycrisp.iss
;
; 安装包里只有程序本体和 ffmpeg。解密服务（wrapper-lite，含 Apple 的库）不打包、不分发：
; 用户勾选「下载解密服务」时，安装程序在用户自己的电脑上从官方地址下载，
; 再交给 Honeycrisp.exe --install-wrapper 解压到 %USERPROFILE%\.honeycrisp\wrapper-lite。
; 下载失败不影响安装，之后可以在软件首页重试，或选择自己下载的文件。
; 简体中文界面：ChineseSimplified.isl 来自 kira-96/Inno-Setup-Chinese-Simplified-Translation（MIT，见 ChineseSimplified-LICENSE.txt）

#ifndef AppVersion
  #define AppVersion "2.1.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\public\Honeycrisp-v" + AppVersion
#endif
#ifndef OutputDir
  #define OutputDir "..\.."
#endif

#define AppName "Honeycrisp"
#define AppExe "Honeycrisp.exe"
#define WrapperPage "https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite"
#define WrapperZip "wrapper-lite-qemu-windows-x86_64.zip"

[Setup]
AppId={{9E5EA5FD-EDF7-4429-9E19-33C468FB5990}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=DerekH-233
AppPublisherURL=https://github.com/DerekH-233/Honeycrisp
AppSupportURL=https://github.com/DerekH-233/Honeycrisp/issues
AppUpdatesURL=https://github.com/DerekH-233/Honeycrisp/releases
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 默认装给当前用户，不弹管理员权限；需要的话可以在对话框里改成所有用户
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename={#AppName}-v{#AppVersion}-setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
chinesesimplified.WrapperGroup=无损 / 杜比全景声：
chinesesimplified.WrapperTask=下载解密服务（约 100 MB，从官方地址下载；不需要无损可以不勾）
chinesesimplified.WrapperDownloading=正在下载解密服务
chinesesimplified.WrapperDownloadingDesc=从官方地址下载 wrapper-lite（约 100 MB），请稍候…
chinesesimplified.WrapperInstalling=正在安装解密服务…
chinesesimplified.WrapperFailed=解密服务没有下载成功（官方服务器偶尔会出错）。%n%nHoneycrisp 会照常安装。之后可以在软件首页点「一键安装解密服务」重试，或在浏览器里下载 {#WrapperZip}，再点「选择已下载的文件」。%n%n官方下载页：{#WrapperPage}
chinesesimplified.WrapperExtractFailed=解密服务下载好了，但解压没有成功。Honeycrisp 会照常安装，之后可以在软件首页重试。
english.WrapperGroup=Lossless / Dolby Atmos:
english.WrapperTask=Download the decryption service (~100 MB, from its official source; skip if you don't need lossless)
english.WrapperDownloading=Downloading the decryption service
english.WrapperDownloadingDesc=Downloading wrapper-lite (~100 MB) from its official source…
english.WrapperInstalling=Installing the decryption service…
english.WrapperFailed=The decryption service could not be downloaded (the official server has occasional errors).%n%nHoneycrisp will still be installed. Later, click "Install decryption service" on its home page to retry, or download {#WrapperZip} in your browser and click "Choose a downloaded file".%n%nOfficial download page: {#WrapperPage}
english.WrapperExtractFailed=The decryption service was downloaded but could not be unpacked. Honeycrisp will still be installed; you can retry from its home page.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "wrapper"; Description: "{cm:WrapperTask}"; GroupDescription: "{cm:WrapperGroup}"; Check: not WrapperAlreadyInstalled

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; 卸载只删程序本体。设置、下载记录、解密服务和登录状态在 %USERPROFILE%\.honeycrisp，保留不动。

[Code]
var
  DownloadPage: TDownloadWizardPage;
  WrapperZipPath: String;

function WrapperAlreadyInstalled: Boolean;
begin
  Result := FileExists(ExpandConstant('{%USERPROFILE}\.honeycrisp\wrapper-lite\wrapper-lite-qemu.exe'));
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard;
begin
  DownloadPage := CreateDownloadPage(CustomMessage('WrapperDownloading'), CustomMessage('WrapperDownloadingDesc'), @OnDownloadProgress);
end;

{ 一个地址最多试 3 次：nightly.link 偶尔返回 500，重试通常就好了 }
function TryDownload(const Url: String): Boolean;
var
  Attempt: Integer;
begin
  Result := False;
  for Attempt := 1 to 3 do
  begin
    DownloadPage.Clear;
    DownloadPage.Add(Url, '{#WrapperZip}', '');
    try
      DownloadPage.Download;
      Result := True;
      Exit;
    except
      Log(Format('下载失败（第 %d 次）：%s：%s', [Attempt, Url, GetExceptionMessage]));
      if DownloadPage.AbortedByUser then
        Exit;
      Sleep(3000 * Attempt);
    end;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpReady) and WizardIsTaskSelected('wrapper') then
  begin
    WrapperZipPath := '';
    DownloadPage.Show;
    try
      if TryDownload('https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite/{#WrapperZip}') or
         TryDownload('https://nightly.link/WorldObservationLog/wrapper/workflows/build-lite/lite/{#WrapperZip}') then
        WrapperZipPath := ExpandConstant('{tmp}\{#WrapperZip}')
      else
        SuppressibleMsgBox(CustomMessage('WrapperFailed'), mbInformation, MB_OK, IDOK);
    finally
      DownloadPage.Hide;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if (CurStep = ssPostInstall) and (WrapperZipPath <> '') then
  begin
    WizardForm.StatusLabel.Caption := CustomMessage('WrapperInstalling');
    { 解压交给 Honeycrisp 自己：和软件里「一键安装」是同一段代码（保留已有的登录数据） }
    if not Exec(ExpandConstant('{app}\{#AppExe}'), '--install-wrapper "' + WrapperZipPath + '"', '',
                SW_HIDE, ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      SuppressibleMsgBox(CustomMessage('WrapperExtractFailed'), mbInformation, MB_OK, IDOK);
  end;
end;
