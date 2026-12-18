#include "RunPilotSession.h"

#if RUNPILOT_ENABLED

#include "HAL/PlatformProcess.h"
#include "Misc/CommandLine.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/FileHelper.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

#include "Windows/WindowsHWrapper.h"

DEFINE_LOG_CATEGORY_STATIC(LogRunPilot, Log, All);

namespace RunPilot
{
const TCHAR* const ConnectorVersion = TEXT("0.1.0");

namespace
{
	constexpr int32 Protocol = 1;
	constexpr double MaxSessionAgeSeconds = 300.0;

	FSession GSession;
	bool bClaimed = false;
	bool bExitWritten = false;

	/** Ends a start before it claimed its run, so nothing is written into a run folder that may not be ours. */
	[[noreturn]] void Refuse(const TCHAR* What)
	{
		UE_LOG(LogRunPilot, Error, TEXT("RunPilot refused this start: %s"), What);
		GLog->Flush();
		::TerminateProcess(::GetCurrentProcess(), 3);
		for (;;)
		{
			::Sleep(1000);
		}
	}

	bool IsBase64Url(const FString& Value, int32 Length)
	{
		if (Value.Len() != Length)
		{
			return false;
		}
		for (const TCHAR C : Value)
		{
			const bool bOk = (C >= 'A' && C <= 'Z') || (C >= 'a' && C <= 'z') || (C >= '0' && C <= '9') || C == '-' || C == '_';
			if (!bOk)
			{
				return false;
			}
		}
		return true;
	}

	bool IsRunId(const FString& Value)
	{
		if (Value.IsEmpty() || Value.Len() > 120 || Value.StartsWith(TEXT(".")))
		{
			return false;
		}
		for (const TCHAR C : Value)
		{
			const bool bOk = (C >= 'A' && C <= 'Z') || (C >= 'a' && C <= 'z') || (C >= '0' && C <= '9') || C == '-' || C == '_' || C == '.';
			if (!bOk)
			{
				return false;
			}
		}
		return true;
	}

	FString ProcessStartIso()
	{
		FILETIME Created, Exited, Kernel, User;
		if (!::GetProcessTimes(::GetCurrentProcess(), &Created, &Exited, &Kernel, &User))
		{
			return FString();
		}
		const int64 Ticks = (static_cast<int64>(Created.dwHighDateTime) << 32) | Created.dwLowDateTime;
		return (FDateTime(1601, 1, 1) + FTimespan(Ticks)).ToIso8601();
	}

	/** Writes all of Text as UTF-8 and flushes it to disk. Disposition CREATE_NEW fails when the file exists. */
	bool WriteAll(const FString& Path, const FString& Text, DWORD Disposition)
	{
		const FTCHARToUTF8 Utf8(*Text);
		const HANDLE File = ::CreateFileW(*Path, GENERIC_WRITE, 0, nullptr, Disposition, FILE_ATTRIBUTE_NORMAL, nullptr);
		if (File == INVALID_HANDLE_VALUE)
		{
			return false;
		}
		DWORD Written = 0;
		const bool bOk = ::WriteFile(File, Utf8.Get(), static_cast<DWORD>(Utf8.Length()), &Written, nullptr)
			&& Written == static_cast<DWORD>(Utf8.Length()) && ::FlushFileBuffers(File);
		::CloseHandle(File);
		return bOk;
	}

	FString Str(const TSharedPtr<FJsonObject>& Object, const TCHAR* Key)
	{
		FString Out;
		return Object->TryGetStringField(Key, Out) ? Out : FString();
	}

	double Num(const TSharedPtr<FJsonObject>& Object, const TCHAR* Key, double Default)
	{
		double Out = Default;
		return Object->TryGetNumberField(Key, Out) ? Out : Default;
	}

	/** The engine's own HTTP listener binds where its config says. A lab game only ever listens on loopback. */
	bool ListenerStaysLocal()
	{
		FString Bind;
		if (GConfig->GetString(TEXT("HTTPServer.Listeners"), TEXT("DefaultBindAddress"), Bind, GEngineIni)
			&& !Bind.IsEmpty() && Bind != TEXT("localhost") && Bind != TEXT("127.0.0.1"))
		{
			return false;
		}
		TArray<FString> Overrides;
		GConfig->GetArray(TEXT("HTTPServer.Listeners"), TEXT("ListenerOverrides"), Overrides, GEngineIni);
		for (const FString& Line : Overrides)
		{
			if (Line.Contains(TEXT("BindAddress"), ESearchCase::IgnoreCase))
			{
				return false;
			}
		}
		return true;
	}
}

FString NormalizedDir(const FString& Path)
{
	FString Out = FPaths::ConvertRelativePathToFull(Path);
	FPaths::NormalizeDirectoryName(Out);
	FPaths::CollapseRelativeDirectories(Out);
	return Out;
}

FString ToJson(const TSharedRef<FJsonObject>& Object)
{
	FString Out;
	const TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
		TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out);
	FJsonSerializer::Serialize(Object, Writer);
	return Out;
}

FString IsoUtcNow()
{
	return FDateTime::UtcNow().ToIso8601();
}

bool WriteJsonFile(const FString& Path, const TSharedRef<FJsonObject>& Object)
{
	const FString Tmp = Path + TEXT(".tmp");
	if (!WriteAll(Tmp, ToJson(Object), CREATE_ALWAYS))
	{
		return false;
	}
	return ::MoveFileExW(*Tmp, *Path, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
}

void AppendText(const FString& Path, const FString& Text)
{
	const FTCHARToUTF8 Utf8(*Text);
	const HANDLE File = ::CreateFileW(*Path, FILE_APPEND_DATA, FILE_SHARE_READ, nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (File == INVALID_HANDLE_VALUE)
	{
		return;
	}
	DWORD Written = 0;
	::WriteFile(File, Utf8.Get(), static_cast<DWORD>(Utf8.Length()), &Written, nullptr);
	::CloseHandle(File);
}

const FSession* Active()
{
	return bClaimed ? &GSession : nullptr;
}

bool Claim()
{
	FString SessionPath;
	if (!FParse::Value(FCommandLine::Get(), TEXT("RunPilotSession="), SessionPath) || SessionPath.IsEmpty())
	{
		return false;
	}

	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *SessionPath))
	{
		Refuse(TEXT("the session file can't be read"));
	}
	TSharedPtr<FJsonObject> S;
	if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), S) || !S.IsValid())
	{
		Refuse(TEXT("the session file isn't JSON"));
	}

	if (static_cast<int32>(Num(S, TEXT("protocol"), -1)) != Protocol)
	{
		Refuse(TEXT("the session speaks another protocol"));
	}
	FDateTime Created;
	if (!FDateTime::ParseIso8601(*Str(S, TEXT("created")), Created))
	{
		Refuse(TEXT("the session has no creation time"));
	}
	const double Age = (FDateTime::UtcNow() - Created).GetTotalSeconds();
	if (Age < -60.0 || Age > MaxSessionAgeSeconds)
	{
		Refuse(TEXT("the session is too old"));
	}
	if (!IsBase64Url(Str(S, TEXT("nonce")), 22) || !IsBase64Url(Str(S, TEXT("token")), 43))
	{
		Refuse(TEXT("the session's nonce or token is malformed"));
	}
	if (Str(S, TEXT("connector")) != TEXT("unreal-native"))
	{
		Refuse(TEXT("the session is for another connector"));
	}

	// The run folder is labRoot\runs\<runId>, and the session file sits in it.
	const FString RunId = Str(S, TEXT("runId"));
	const FString RunDir = NormalizedDir(Str(S, TEXT("runDir")));
	const FString LabRuns = NormalizedDir(Str(S, TEXT("labRoot")) / TEXT("runs"));
	if (!IsRunId(RunId) || Str(S, TEXT("labRoot")).IsEmpty() || !RunDir.Equals(LabRuns / RunId, ESearchCase::IgnoreCase))
	{
		Refuse(TEXT("the run folder isn't the lab's folder for this run"));
	}
	if (!NormalizedDir(FPaths::GetPath(SessionPath)).Equals(RunDir, ESearchCase::IgnoreCase)
		|| !FPaths::GetCleanFilename(SessionPath).Equals(TEXT("session.json"), ESearchCase::IgnoreCase))
	{
		Refuse(TEXT("the session file isn't in its run folder"));
	}

	// Saves and settings: RunPilot starts the game with -UserDir=<run folder>\persist, so everything the game writes
	// lands there. A start where the engine resolved any other user folder ends here, before game code runs.
	const FString PersistDir = NormalizedDir(Str(S, TEXT("persistDir")));
	if (!PersistDir.Equals(RunDir / TEXT("persist"), ESearchCase::IgnoreCase))
	{
		Refuse(TEXT("the session's persist folder isn't in its run folder"));
	}
	if (!NormalizedDir(FPaths::ProjectUserDir()).Equals(PersistDir, ESearchCase::IgnoreCase)
		|| !FPaths::IsUnderDirectory(NormalizedDir(FPaths::ProjectSavedDir()), PersistDir))
	{
		Refuse(TEXT("the game's user folder isn't the run's persist folder"));
	}

	// Offline and single player: no listen server, no dedicated server.
	const FString CommandLine = FCommandLine::Get();
	if (CommandLine.Contains(TEXT("?listen"), ESearchCase::IgnoreCase) || FParse::Param(*CommandLine, TEXT("server"))
		|| FParse::Param(*CommandLine, TEXT("listen")))
	{
		Refuse(TEXT("the command line asks for network play"));
	}
	if (!ListenerStaysLocal())
	{
		Refuse(TEXT("the engine's HTTP listener config binds beyond loopback"));
	}

	// The claim: guard.json is created new, so a second start of the same session ends here.
	const TSharedRef<FJsonObject> Guard = MakeShared<FJsonObject>();
	Guard->SetNumberField(TEXT("pid"), FPlatformProcess::GetCurrentProcessId());
	Guard->SetStringField(TEXT("processStart"), ProcessStartIso());
	Guard->SetStringField(TEXT("guard"), ConnectorVersion);
	Guard->SetStringField(TEXT("runId"), RunId);
	Guard->SetStringField(TEXT("userDir"), TEXT("persist"));
	Guard->SetBoolField(TEXT("finished"), true);
	if (!WriteAll(RunDir / TEXT("guard.json"), ToJson(Guard), CREATE_NEW))
	{
		Refuse(TEXT("the session was used already"));
	}

	GSession.RunId = RunId;
	GSession.RunDir = RunDir;
	GSession.PersistDir = PersistDir;
	GSession.Token = Str(S, TEXT("token"));
	GSession.Game = Str(S, TEXT("game"));
	GSession.Port = FMath::Clamp(static_cast<int32>(Num(S, TEXT("port"), 17630)), 1024, 65000);
	GSession.LeaseTtlMs = FMath::Clamp(static_cast<int32>(Num(S, TEXT("leaseTtlMs"), 5000)), 1000, 60000);
	GSession.OrphanExitMinutes = FMath::Max(0.0, Num(S, TEXT("orphanExitMinutes"), 10.0));
	GSession.ReturnFocusHwnd = static_cast<uint64>(FMath::Max(0.0, Num(S, TEXT("returnFocusHwnd"), 0.0)));
	const TSharedPtr<FJsonObject>* Window = nullptr;
	if (S->TryGetObjectField(TEXT("window"), Window))
	{
		GSession.WindowWidth = static_cast<int32>(Num(*Window, TEXT("width"), 1280));
		GSession.WindowHeight = static_cast<int32>(Num(*Window, TEXT("height"), 720));
	}
	bClaimed = true;

	// The token leaves the file: only this process and the bridge that wrote it know it from here on.
	S->RemoveField(TEXT("token"));
	if (!WriteJsonFile(SessionPath, S.ToSharedRef()))
	{
		LabExit(TEXT("guard:token-not-removed"), 3);
	}
	UE_LOG(LogRunPilot, Display, TEXT("RunPilot run %s claimed; saves and settings go to the run's persist folder."), *RunId);
	return true;
}

void LabExit(const FString& Reason, int32 Code)
{
	if (bClaimed && !bExitWritten)
	{
		bExitWritten = true;
		const TSharedRef<FJsonObject> Exit = MakeShared<FJsonObject>();
		Exit->SetStringField(TEXT("reason"), Reason);
		Exit->SetNumberField(TEXT("code"), Code);
		Exit->SetNumberField(TEXT("frame"), static_cast<double>(GFrameCounter));
		Exit->SetStringField(TEXT("utc"), IsoUtcNow());
		WriteJsonFile(GSession.RunDir / TEXT("exit.json"), Exit);
	}
	UE_LOG(LogRunPilot, Display, TEXT("RunPilot ends the game: %s"), *Reason);
	GLog->Flush();
	::TerminateProcess(::GetCurrentProcess(), static_cast<UINT>(Code));
	for (;;)
	{
		::Sleep(1000);
	}
}

void NoteGameExit()
{
	if (!bClaimed || bExitWritten)
	{
		return;
	}
	bExitWritten = true;
	const TSharedRef<FJsonObject> Exit = MakeShared<FJsonObject>();
	Exit->SetStringField(TEXT("reason"), TEXT("game-exit"));
	Exit->SetNumberField(TEXT("code"), 0);
	Exit->SetNumberField(TEXT("frame"), static_cast<double>(GFrameCounter));
	Exit->SetStringField(TEXT("utc"), IsoUtcNow());
	WriteJsonFile(GSession.RunDir / TEXT("exit.json"), Exit);
}
}

#endif
