#include "RunPilotServer.h"

#if RUNPILOT_ENABLED

#include "RunPilotSession.h"

#include "Camera/PlayerCameraManager.h"
#include "Dom/JsonValue.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/GameStateBase.h"
#include "GameFramework/HUD.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/PlayerController.h"
#include "HttpServerModule.h"
#include "HttpServerResponse.h"
#include "IHttpRouter.h"
#include "IImageWrapper.h"
#include "IImageWrapperModule.h"
#include "ImageUtils.h"
#include "InputKeyEventArgs.h"
#include "JsonObjectConverter.h"
#include "Kismet/GameplayStatics.h"
#include "Misc/App.h"
#include "Misc/EngineVersion.h"
#include "Misc/FileHelper.h"
#include "Misc/OutputDevice.h"
#include "Misc/Paths.h"
#include "Misc/ScopeLock.h"
#include "Modules/ModuleManager.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "UnrealClient.h"

#include "Windows/WindowsHWrapper.h"

namespace RunPilot
{
namespace
{
	constexpr int32 EventRingSize = 8192;
	constexpr int32 LogRingSize = 4096;
	constexpr int32 MaxBody = 1024 * 1024;
	constexpr int32 MaxWaitMs = 25000;
	constexpr int32 JobsKept = 256;
	constexpr int32 RequestIdsKept = 64;
	constexpr int32 ReadyFrames = 30;
	constexpr double FrameWaitS = 3.0;

	/** Packages whose properties are the engine's, not the game's: state.get leaves them out unless asked. */
	const TCHAR* const EnginePackages[] = {
		TEXT("/Script/CoreUObject"), TEXT("/Script/Engine"), TEXT("/Script/InputCore"), TEXT("/Script/UMG"),
		TEXT("/Script/SlateCore"), TEXT("/Script/Slate"), TEXT("/Script/AIModule"), TEXT("/Script/NavigationSystem"),
		TEXT("/Script/EnhancedInput"), TEXT("/Script/GameplayTags"), TEXT("/Script/PhysicsCore"), TEXT("/Script/Chaos"),
		TEXT("/Script/MovieScene"), TEXT("/Script/LevelSequence"), TEXT("/Script/Niagara"), TEXT("/Script/CommonUI"),
		TEXT("/Script/GameplayAbilities"), TEXT("/Script/ModularGameplay"), TEXT("/Script/AudioMixer"),
	};

	bool IsEngineClass(const UClass* Owner)
	{
		if (Owner == nullptr)
		{
			return true;
		}
		const FString Package = Owner->GetPackage()->GetName();
		for (const TCHAR* Engine : EnginePackages)
		{
			if (Package == Engine)
			{
				return true;
			}
		}
		return false;
	}

	/** Names for marks and saved frames: ^[a-z0-9][a-z0-9-]{0,39}$, so they are safe in a file name. */
	bool IsName(const FString& Value)
	{
		if (Value.IsEmpty() || Value.Len() > 40)
		{
			return false;
		}
		for (int32 I = 0; I < Value.Len(); ++I)
		{
			const TCHAR C = Value[I];
			const bool bOk = (C >= 'a' && C <= 'z') || (C >= '0' && C <= '9') || (C == '-' && I > 0);
			if (!bOk)
			{
				return false;
			}
		}
		return true;
	}

	bool IsRequestId(const FString& Value)
	{
		if (Value.IsEmpty() || Value.Len() > 64)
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

	const FString* Header(const FHttpServerRequest& Request, const TCHAR* Name)
	{
		for (const TPair<FString, TArray<FString>>& Pair : Request.Headers)
		{
			if (Pair.Key.Equals(Name, ESearchCase::IgnoreCase) && Pair.Value.Num() > 0)
			{
				return &Pair.Value[0];
			}
		}
		return nullptr;
	}

	void AddHeader(FHttpServerResponse& Response, const TCHAR* Name, const FString& Value)
	{
		Response.Headers.FindOrAdd(Name).Add(Value);
	}

	/** Compares in time that depends only on the lengths, so the token can't be guessed a character at a time. */
	bool SameSecret(const FString& A, const FString& B)
	{
		const int32 Len = FMath::Max(A.Len(), B.Len());
		uint32 Diff = static_cast<uint32>(A.Len() ^ B.Len());
		for (int32 I = 0; I < Len; ++I)
		{
			const uint32 X = I < A.Len() ? static_cast<uint32>(A[I]) : 0u;
			const uint32 Y = I < B.Len() ? static_cast<uint32>(B[I]) : 0u;
			Diff |= X ^ Y;
		}
		return Diff == 0;
	}

	uint32 Fnv1a(const FString& Text)
	{
		uint32 Hash = 2166136261u;
		const FTCHARToUTF8 Utf8(*Text);
		for (int32 I = 0; I < Utf8.Length(); ++I)
		{
			Hash ^= static_cast<uint8>(Utf8.Get()[I]);
			Hash *= 16777619u;
		}
		return Hash;
	}

	/** The signature's text: numbers become #, so one error that names a new number each time is one sig. */
	FString SigText(const FString& Text)
	{
		FString Out;
		Out.Reserve(Text.Len());
		bool bInNumber = false;
		for (const TCHAR C : Text)
		{
			if (FChar::IsDigit(C) || (bInNumber && FChar::IsHexDigit(C)))
			{
				if (!bInNumber)
				{
					Out.AppendChar('#');
				}
				bInNumber = true;
			}
			else
			{
				bInNumber = false;
				Out.AppendChar(C);
			}
		}
		return Out;
	}

	double Round(double X, double Places = 100.0)
	{
		return FMath::RoundToDouble(X * Places) / Places;
	}

	TArray<TSharedPtr<FJsonValue>> Vec(const FVector& V)
	{
		TArray<TSharedPtr<FJsonValue>> Out;
		Out.Add(MakeShared<FJsonValueNumber>(Round(V.X)));
		Out.Add(MakeShared<FJsonValueNumber>(Round(V.Y)));
		Out.Add(MakeShared<FJsonValueNumber>(Round(V.Z)));
		return Out;
	}

	TArray<TSharedPtr<FJsonValue>> NoValues()
	{
		return TArray<TSharedPtr<FJsonValue>>();
	}

	FString Arg(const TSharedPtr<FJsonObject>& Args, const TCHAR* Name)
	{
		FString Out;
		return Args.IsValid() && Args->TryGetStringField(Name, Out) ? Out : FString();
	}

	bool ArgNumber(const TSharedPtr<FJsonObject>& Args, const TCHAR* Name, double& Out)
	{
		return Args.IsValid() && Args->TryGetNumberField(Name, Out);
	}

	TArray<FString> ArgList(const TSharedPtr<FJsonObject>& Args, const TCHAR* Name)
	{
		TArray<FString> Out;
		const TArray<TSharedPtr<FJsonValue>>* List = nullptr;
		if (Args.IsValid() && Args->TryGetArrayField(Name, List))
		{
			for (const TSharedPtr<FJsonValue>& Item : *List)
			{
				FString Text;
				if (Item.IsValid() && Item->TryGetString(Text))
				{
					Out.Add(Text);
				}
			}
		}
		return Out;
	}

	/**
	 * The game's own properties of an object (or the named ones, or all with bAll), as JSON. An object reference is
	 * given by name, never followed: a component would otherwise bring all of its engine state along.
	 */
	TSharedRef<FJsonObject> Reflect(UObject* Object, const TArray<FString>& Only, bool bAll)
	{
		const TSharedRef<FJsonObject> Out = MakeShared<FJsonObject>();
		Out->SetStringField(TEXT("class"), Object->GetClass()->GetName());
		Out->SetStringField(TEXT("name"), Object->GetName());
		const TSharedRef<FJsonObject> Props = MakeShared<FJsonObject>();
		for (TFieldIterator<FProperty> It(Object->GetClass()); It; ++It)
		{
			FProperty* Property = *It;
			const FString PropName = Property->GetName();
			const bool bWanted = Only.Num() > 0 ? Only.Contains(PropName) : (bAll || !IsEngineClass(Property->GetOwnerClass()));
			if (!bWanted || Property->HasAnyPropertyFlags(CPF_Deprecated)
				|| Property->IsA<FMulticastDelegateProperty>() || Property->IsA<FDelegateProperty>())
			{
				continue;
			}
			const void* Value = Property->ContainerPtrToValuePtr<void>(Object);
			if (const FObjectPropertyBase* Reference = CastField<FObjectPropertyBase>(Property))
			{
				const UObject* Target = Reference->GetObjectPropertyValue(Value);
				if (Target != nullptr)
				{
					Props->SetStringField(PropName, Target->GetName());
				}
				else
				{
					Props->SetField(PropName, MakeShared<FJsonValueNull>());
				}
				continue;
			}
			const TSharedPtr<FJsonValue> Json = FJsonObjectConverter::UPropertyToJsonValue(Property, Value);
			if (Json.IsValid())
			{
				Props->SetField(PropName, Json);
			}
		}
		Out->SetObjectField(TEXT("props"), Props);
		return Out;
	}

	namespace Levels
	{
		FString Name(ELogVerbosity::Type Verbosity)
		{
			switch (Verbosity & ELogVerbosity::VerbosityMask)
			{
			case ELogVerbosity::Fatal: return TEXT("fatal");
			case ELogVerbosity::Error: return TEXT("error");
			case ELogVerbosity::Warning: return TEXT("warning");
			case ELogVerbosity::Display: return TEXT("message");
			default: return TEXT("info");
			}
		}

		int32 Rank(const FString& Level)
		{
			if (Level == TEXT("fatal")) { return 5; }
			if (Level == TEXT("error")) { return 4; }
			if (Level == TEXT("warning")) { return 3; }
			if (Level == TEXT("message")) { return 2; }
			return 1;
		}
	}
}

/** Takes log lines from any thread; the game thread drains them into the ring once a frame. */
class FLogCapture final : public FOutputDevice
{
public:
	struct FLine
	{
		FString Level;
		FString Category;
		FString Text;
		double T = 0.0;
		uint64 Frame = 0;
	};

	virtual void Serialize(const TCHAR* Text, ELogVerbosity::Type Verbosity, const FName& Category) override
	{
		const int32 Level = Verbosity & ELogVerbosity::VerbosityMask;
		if (Text == nullptr || Level == ELogVerbosity::NoLogging || Level > ELogVerbosity::Log)
		{
			return;
		}
		FLine Line;
		Line.Level = Levels::Name(Verbosity);
		Line.Category = Category.ToString();
		Line.Text = FString(Text).Left(2000);
		Line.T = FPlatformTime::Seconds();
		Line.Frame = GFrameCounter;
		FScopeLock Lock(&Guard);
		Pending.Add(MoveTemp(Line));
		if (Pending.Num() > LogRingSize)
		{
			Pending.RemoveAt(0, Pending.Num() - LogRingSize);
		}
	}

	virtual bool CanBeUsedOnAnyThread() const override { return true; }
	virtual bool CanBeUsedOnMultipleThreads() const override { return true; }

	TArray<FLine> Take()
	{
		FScopeLock Lock(&Guard);
		TArray<FLine> Out = MoveTemp(Pending);
		Pending.Reset();
		return Out;
	}

private:
	FCriticalSection Guard;
	TArray<FLine> Pending;
};

FServer::FServer()
{
	StartedAt = FPlatformTime::Seconds();
	RegisterCommands();
}

FServer::~FServer()
{
	if (TickHandle.IsValid())
	{
		FTSTicker::GetCoreTicker().RemoveTicker(TickHandle);
	}
	if (LogCapture.IsValid() && GLog != nullptr)
	{
		GLog->RemoveOutputDevice(LogCapture.Get());
	}
	if (Router.IsValid() && Preprocessor.IsValid())
	{
		Router->UnregisterRequestPreprocessor(Preprocessor);
	}
	if (FrameAskedAt > 0.0)
	{
		StopAskingFrame();
	}
}

void FServer::Start()
{
	const FSession& Session = *Active();
	LogCapture = MakeUnique<FLogCapture>();
	GLog->AddOutputDevice(LogCapture.Get());

	// The session's port, or the next free one of the 20 after it. The listener binds to loopback: the session check
	// already refused any engine config that would bind it wider.
	FHttpServerModule& Http = FHttpServerModule::Get();
	for (int32 Offset = 0; Offset <= 20 && !Router.IsValid(); ++Offset)
	{
		Router = Http.GetHttpRouter(Session.Port + Offset, true);
		if (Router.IsValid())
		{
			Port = Session.Port + Offset;
		}
	}
	if (!Router.IsValid())
	{
		LabExit(TEXT("arming:no-free-port"), 3);
	}
	Preprocessor = Router->RegisterRequestPreprocessor(FHttpRequestHandler::CreateRaw(this, &FServer::Handle));
	Http.StartAllListeners();
	TickHandle = FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateRaw(this, &FServer::Tick), 0.0f);
	WriteHello();
}

UWorld* FServer::GameWorld() const
{
	if (GEngine == nullptr)
	{
		return nullptr;
	}
	for (const FWorldContext& Context : GEngine->GetWorldContexts())
	{
		if (Context.WorldType == EWorldType::Game && Context.World() != nullptr)
		{
			return Context.World();
		}
	}
	return nullptr;
}

void FServer::MapLoaded(UWorld* World)
{
	if (World == nullptr || World->WorldType != EWorldType::Game)
	{
		return;
	}
	if (World->GetNetMode() != NM_Standalone)
	{
		LabExit(TEXT("lobby"), 3);
	}
	Scene = World->GetMapName();
	bWorldLoaded = true;
	FramesSinceLoad = 0;
	Watched.Reset();
	const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
	Data->SetStringField(TEXT("scene"), Scene);
	Emit(TEXT("scene.changed"), Data);
}

void FServer::GameExiting()
{
	NoteGameExit();
}

bool FServer::Tick(float DeltaTime)
{
	const FSession& Session = *Active();
	const double Now = FPlatformTime::Seconds();
	if (QuitAt > 0.0 && Now >= QuitAt)
	{
		LabExit(TEXT("quit-requested"), 0);
	}

	UWorld* World = GameWorld();
	if (World != nullptr && World->GetNetMode() != NM_Standalone)
	{
		LabExit(TEXT("lobby"), 3);
	}

	if (bWorldLoaded && !bReady && World != nullptr && World->GetFirstPlayerController() != nullptr && ++FramesSinceLoad >= ReadyFrames)
	{
		bReady = true;
		Emit(TEXT("harness.ready"), MakeShared<FJsonObject>());
		WriteHello();
		// The game came up in front: give the foreground back to the window the bridge saw before the launch.
		const HWND Return = reinterpret_cast<HWND>(static_cast<UPTRINT>(Session.ReturnFocusHwnd));
		if (!bFocusReturned && Return != nullptr && ::IsWindow(Return) && ::IsWindowVisible(Return))
		{
			::SetForegroundWindow(Return);
		}
		bFocusReturned = true;
	}

	if (!LeaseId.IsEmpty() && Now > LeaseUntil)
	{
		EndLease();
		Emit(TEXT("harness.lease_expired"), MakeShared<FJsonObject>());
	}
	if (LeaseId.IsEmpty() && Session.OrphanExitMinutes > 0.0
		&& Now - FMath::Max(LastLeaseEnd, StartedAt) > Session.OrphanExitMinutes * 60.0)
	{
		LabExit(TEXT("orphan"), 0);
	}

	APlayerController* Controller = World != nullptr ? World->GetFirstPlayerController() : nullptr;
	for (int32 I = Held.Num() - 1; I >= 0; --I)
	{
		if (Held[I].ReleaseAt > 0.0 && Now >= Held[I].ReleaseAt)
		{
			if (Controller != nullptr)
			{
				Controller->InputKey(FInputKeyEventArgs::CreateSimulated(Held[I].Key, IE_Released, 0.0f));
			}
			Held.RemoveAt(I);
		}
	}

	TickJobs(Now);
	DrainLogs();
	if (Now >= NextWatch)
	{
		NextWatch = Now + 0.1;
		WatchState();
	}
	AnswerWaits(false);
	if (!EventLines.IsEmpty())
	{
		AppendText(Session.RunDir / TEXT("events.jsonl"), EventLines);
		EventLines.Reset();
	}
	if (!LogLines.IsEmpty())
	{
		AppendText(Session.RunDir / TEXT("logs.jsonl"), LogLines);
		LogLines.Reset();
	}
	return true;
}

// ---- requests ---------------------------------------------------------------------------------------------------

bool FServer::Handle(const FHttpServerRequest& Request, const FHttpResultCallback& Done)
{
	const FSession& Session = *Active();

	// 1. Host must name this listener; 2. a browser's headers are refused; 3. the bearer token must match.
	const FString* Host = Header(Request, TEXT("Host"));
	if (Host == nullptr || *Host != FString::Printf(TEXT("127.0.0.1:%d"), Port))
	{
		Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("wrong Host")))));
		return true;
	}
	for (const TPair<FString, TArray<FString>>& Pair : Request.Headers)
	{
		if (Pair.Key.Equals(TEXT("Origin"), ESearchCase::IgnoreCase) || Pair.Key.StartsWith(TEXT("Sec-Fetch-"), ESearchCase::IgnoreCase))
		{
			Done(Respond(403, Error(Failure(403, TEXT("forbidden"), TEXT("browser requests are refused")))));
			return true;
		}
	}
	const FString* Authorization = Header(Request, TEXT("Authorization"));
	if (Authorization == nullptr || !SameSecret(*Authorization, TEXT("Bearer ") + Session.Token))
	{
		Done(Respond(401, Error(Failure(401, TEXT("unauthorized"), FString()))));
		return true;
	}

	// 4. The route and its method.
	FString Path = Request.FullPath.GetPath();
	int32 Query = INDEX_NONE;
	if (Path.FindChar('?', Query))
	{
		Path.LeftInline(Query);
	}
	const bool bGet = Request.Verb == EHttpServerRequestVerbs::VERB_GET;
	const bool bPost = Request.Verb == EHttpServerRequestVerbs::VERB_POST;
	FString JobId;
	bool bCancel = false;
	if (Path.StartsWith(TEXT("/v1/jobs/")))
	{
		JobId = Path.Mid(9);
		bCancel = JobId.EndsWith(TEXT("/cancel"));
		if (bCancel)
		{
			JobId.LeftChopInline(7);
		}
		if (JobId.Contains(TEXT("/")))
		{
			JobId.Reset();
		}
	}
	static const TSet<FString> GetRoutes = {
		TEXT("/v1/hello"), TEXT("/v1/health"), TEXT("/v1/commands"), TEXT("/v1/events"), TEXT("/v1/logs"), TEXT("/v1/capture") };
	static const TSet<FString> PostRoutes = { TEXT("/v1/call"), TEXT("/v1/lease"), TEXT("/v1/quit") };
	const bool bKnownGet = GetRoutes.Contains(Path) || (!JobId.IsEmpty() && !bCancel);
	const bool bKnownPost = PostRoutes.Contains(Path) || (!JobId.IsEmpty() && bCancel);
	if (!bKnownGet && !bKnownPost)
	{
		Done(Respond(404, Error(Failure(404, TEXT("not_found"), TEXT("no such path")))));
		return true;
	}
	if ((bKnownGet && !bGet) || (bKnownPost && !bPost))
	{
		Done(Respond(405, Error(Failure(405, TEXT("method_not_allowed"), TEXT("wrong method")))));
		return true;
	}

	if (bGet)
	{
		if (Path == TEXT("/v1/hello"))
		{
			Done(Respond(200, Ok(Hello())));
		}
		else if (Path == TEXT("/v1/health"))
		{
			Done(Respond(200, Ok(Health())));
		}
		else if (Path == TEXT("/v1/commands"))
		{
			Done(Respond(200, Ok(CommandList())));
		}
		else if (Path == TEXT("/v1/events"))
		{
			Events(Request.QueryParams, Done);
		}
		else if (Path == TEXT("/v1/logs"))
		{
			Logs(Request.QueryParams, Done);
		}
		else if (Path == TEXT("/v1/capture"))
		{
			Capture(Request.QueryParams, Done);
		}
		else if (const TSharedPtr<FJsonObject>* Job = Jobs.Find(JobId))
		{
			const int32 WaitMs = Request.QueryParams.Contains(TEXT("waitMs"))
				? FMath::Clamp(FCString::Atoi(*Request.QueryParams[TEXT("waitMs")]), 0, MaxWaitMs) : 0;
			const bool bRunning = Running.ContainsByPredicate([&JobId](const FRunning& Run) { return Run.Id == JobId; });
			if (bRunning && WaitMs > 0)
			{
				FJobWait Wait;
				Wait.Id = JobId;
				Wait.Done = Done;
				Wait.Until = FPlatformTime::Seconds() + WaitMs / 1000.0;
				JobWaits.Add(MoveTemp(Wait));
			}
			else
			{
				// 202 while it runs; an ended job answers with the status it ended with.
				Done(Respond(bRunning ? 202 : JobCodes.FindRef(JobId, 200), (*Job).ToSharedRef()));
			}
		}
		else
		{
			Done(Respond(404, Error(Failure(404, TEXT("not_found"), TEXT("no such job")))));
		}
		return true;
	}

	// 5. A POST is JSON, has a length, and is at most 1 MiB.
	const FString* ContentType = Header(Request, TEXT("Content-Type"));
	if (ContentType == nullptr || !ContentType->StartsWith(TEXT("application/json"), ESearchCase::IgnoreCase))
	{
		Done(Respond(415, Error(Failure(415, TEXT("unsupported_media"), TEXT("the body must be JSON")))));
		return true;
	}
	const FString* Length = Header(Request, TEXT("Content-Length"));
	if (Length == nullptr)
	{
		Done(Respond(411, Error(Failure(411, TEXT("length_required"), TEXT("the body has no length")))));
		return true;
	}
	if (FCString::Atoi64(**Length) > MaxBody || Request.Body.Num() > MaxBody)
	{
		Done(Respond(413, Error(Failure(413, TEXT("too_large"), TEXT("the body is over 1 MiB")))));
		return true;
	}
	const FUTF8ToTCHAR Text(reinterpret_cast<const ANSICHAR*>(Request.Body.GetData()), Request.Body.Num());
	TSharedPtr<FJsonObject> Body;
	if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(FString(Text.Length(), Text.Get())), Body) || !Body.IsValid())
	{
		Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("the body isn't a JSON object")))));
		return true;
	}

	if (Path == TEXT("/v1/call"))
	{
		Call(Body, Done);
	}
	else if (Path == TEXT("/v1/lease"))
	{
		Lease(Body, Done);
	}
	else if (Path == TEXT("/v1/quit"))
	{
		Quit(Body, Done);
	}
	else if (!LeaseLive() || Arg(Body, TEXT("leaseId")) != LeaseId)
	{
		Done(Respond(409, Error(NeedsLease(TEXT("a job cancel needs the current lease")))));
	}
	else if (Jobs.Contains(JobId))
	{
		// A job that already ended stays as it ended; a running one ends "cancelled" and lets go of its key.
		const int32 Index = Running.IndexOfByPredicate([&JobId](const FRunning& Run) { return Run.Id == JobId; });
		if (Index != INDEX_NONE)
		{
			FinishJob(Index, nullptr, Failure(200, TEXT("cancelled"), TEXT("the job was cancelled")), TEXT("cancelled"));
		}
		const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
		R->SetStringField(TEXT("cancelled"), JobId);
		Done(Respond(200, Ok(R)));
	}
	else
	{
		Done(Respond(404, Error(Failure(404, TEXT("not_found"), TEXT("no such job")))));
	}
	return true;
}

TSharedRef<FJsonObject> FServer::Hello() const
{
	const FSession& Session = *Active();
	const TSharedRef<FJsonObject> H = MakeShared<FJsonObject>();
	H->SetNumberField(TEXT("protocol"), 1);
	H->SetNumberField(TEXT("protocolMinor"), 1);
	H->SetStringField(TEXT("runId"), Session.RunId);
	H->SetNumberField(TEXT("pid"), FPlatformProcess::GetCurrentProcessId());
	H->SetNumberField(TEXT("port"), Port);

	const TSharedRef<FJsonObject> Plugin = MakeShared<FJsonObject>();
	Plugin->SetStringField(TEXT("guid"), TEXT("com.Mentalize.RunPilot.Unreal"));
	Plugin->SetStringField(TEXT("version"), ConnectorVersion);
	H->SetObjectField(TEXT("plugin"), Plugin);

	const TSharedRef<FJsonObject> Game = MakeShared<FJsonObject>();
	Game->SetStringField(TEXT("project"), FApp::GetProjectName());
	Game->SetStringField(TEXT("version"), FApp::GetBuildVersion());
	Game->SetStringField(TEXT("engine"), FEngineVersion::Current().ToString(EVersionComponent::Patch));
	Game->SetStringField(TEXT("buildId"), FString());
	H->SetObjectField(TEXT("game"), Game);

	H->SetBoolField(TEXT("ready"), bReady);
	if (bReady)
	{
		H->SetField(TEXT("why"), MakeShared<FJsonValueNull>());
	}
	else
	{
		H->SetStringField(TEXT("why"), bWorldLoaded ? TEXT("the map is starting") : TEXT("the map is loading"));
	}
	H->SetStringField(TEXT("stage"), bReady ? TEXT("run") : TEXT("boot"));
	H->SetBoolField(TEXT("armed"), true);

	const TSharedRef<FJsonObject> Layer = MakeShared<FJsonObject>();
	Layer->SetStringField(TEXT("name"), TEXT("user_dir"));
	Layer->SetStringField(TEXT("state"), TEXT("ok"));
	Layer->SetStringField(TEXT("detail"), TEXT("saves and settings go to the run's persist folder"));
	TArray<TSharedPtr<FJsonValue>> Layers;
	Layers.Add(MakeShared<FJsonValueObject>(Layer));
	H->SetArrayField(TEXT("layers"), Layers);

	const TSharedRef<FJsonObject> StartInfo = MakeShared<FJsonObject>();
	StartInfo->SetStringField(TEXT("mode"), TEXT("game"));
	StartInfo->SetArrayField(TEXT("on"), NoValues());
	StartInfo->SetArrayField(TEXT("leftOut"), NoValues());
	StartInfo->SetArrayField(TEXT("missing"), NoValues());
	H->SetObjectField(TEXT("start"), StartInfo);

	const TSharedRef<FJsonObject> Connector = MakeShared<FJsonObject>();
	Connector->SetStringField(TEXT("id"), TEXT("unreal-native"));
	Connector->SetNumberField(TEXT("tier"), 1);
	Connector->SetStringField(TEXT("version"), ConnectorVersion);
	H->SetObjectField(TEXT("connector"), Connector);
	H->SetField(TEXT("adapter"), MakeShared<FJsonValueNull>());

	TArray<TSharedPtr<FJsonValue>> Capabilities;
	for (const FString& CommandName : CommandOrder)
	{
		Capabilities.Add(MakeShared<FJsonValueString>(CommandName));
	}
	H->SetArrayField(TEXT("capabilities"), Capabilities);

	const TSharedRef<FJsonObject> Safety = MakeShared<FJsonObject>();
	Safety->SetStringField(TEXT("saveMode"), TEXT("ue-userdir"));
	Safety->SetBoolField(TEXT("persistRedirected"), true);
	Safety->SetBoolField(TEXT("singlePlayer"), true);
	Safety->SetStringField(TEXT("listener"), TEXT("127.0.0.1"));
	H->SetObjectField(TEXT("safety"), Safety);
	H->SetArrayField(TEXT("plugins"), NoValues());
	return H;
}

TSharedRef<FJsonObject> FServer::Health() const
{
	UWorld* World = GameWorld();
	const double Delta = FApp::GetDeltaTime();
	const TSharedRef<FJsonObject> H = MakeShared<FJsonObject>();
	H->SetNumberField(TEXT("frame"), static_cast<double>(GFrameCounter));
	H->SetNumberField(TEXT("frameAgeMs"), 0);
	H->SetNumberField(TEXT("fps"), Delta > 0.0 ? Round(1.0 / Delta, 10.0) : 0.0);
	H->SetStringField(TEXT("scene"), Scene);
	H->SetBoolField(TEXT("paused"), World != nullptr && World->IsPaused());
	H->SetNumberField(TEXT("timeScale"), World != nullptr ? UGameplayStatics::GetGlobalTimeDilation(World) : 1.0);
	const bool bFocused = GEngine != nullptr && GEngine->GameViewport != nullptr && GEngine->GameViewport->Viewport != nullptr
		&& GEngine->GameViewport->Viewport->HasFocus();
	H->SetBoolField(TEXT("focused"), bFocused);
	H->SetNumberField(TEXT("queue"), 0);
	H->SetBoolField(TEXT("requestIds"), true);
	H->SetBoolField(TEXT("stalled"), false);
	H->SetBoolField(TEXT("ready"), bReady);
	H->SetStringField(TEXT("owner"), LeaseLive() ? TEXT("Claude") : TEXT("Human"));
	return H;
}

TSharedRef<FJsonObject> FServer::CommandList() const
{
	TArray<TSharedPtr<FJsonValue>> List;
	for (const FString& CommandName : CommandOrder)
	{
		const FCommand& Command = Commands[CommandName];
		const TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
		Item->SetStringField(TEXT("name"), Command.Name);
		Item->SetStringField(TEXT("summary"), Command.Summary);
		Item->SetBoolField(TEXT("mutates"), Command.bMutates);
		Item->SetArrayField(TEXT("needs"), NoValues());
		const TSharedRef<FJsonObject> ArgInfo = MakeShared<FJsonObject>();
		for (const TPair<FString, FString>& A : Command.Args)
		{
			const TSharedRef<FJsonObject> Info = MakeShared<FJsonObject>();
			Info->SetStringField(TEXT("type"), A.Value.Replace(TEXT("?"), TEXT("")));
			Info->SetBoolField(TEXT("required"), !A.Value.EndsWith(TEXT("?")));
			ArgInfo->SetObjectField(A.Key, Info);
		}
		Item->SetObjectField(TEXT("args"), ArgInfo);
		List.Add(MakeShared<FJsonValueObject>(Item));
	}
	const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
	Result->SetArrayField(TEXT("commands"), List);
	return Result;
}

void FServer::WriteHello() const
{
	WriteJsonFile(Active()->RunDir / TEXT("hello.json"), Hello());
}

void FServer::Call(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done)
{
	const FString CommandName = Arg(Body, TEXT("command"));
	const FString RequestId = Arg(Body, TEXT("requestId"));
	if (!RequestId.IsEmpty() && !IsRequestId(RequestId))
	{
		Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("requestId must be 1 to 64 letters, digits, - or _")))));
		return;
	}
	if (const TPair<FString, FString>* Seen = RequestIds.Find(RequestId))
	{
		const TSharedPtr<FJsonObject>* Job = Jobs.Find(Seen->Value);
		if (Seen->Key != CommandName || Job == nullptr)
		{
			Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("this requestId was used for another call")))));
		}
		else
		{
			const bool bRunning = Running.ContainsByPredicate([Seen](const FRunning& Run) { return Run.Id == Seen->Value; });
			Done(Respond(bRunning ? 202 : 200, (*Job).ToSharedRef()));
		}
		return;
	}
	double Timeout = 30000;
	if (ArgNumber(Body, TEXT("timeoutMs"), Timeout) && (Timeout < 1 || Timeout > 3600000))
	{
		Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("timeoutMs is 1 to 3600000")))));
		return;
	}
	const FCommand* Command = Commands.Find(CommandName);
	if (Command == nullptr)
	{
		Done(Respond(404, Error(Failure(404, TEXT("not_found"), FString::Printf(TEXT("no command %s"), *CommandName.Left(64))))));
		return;
	}
	if (Command->bMutates)
	{
		const FString Given = Arg(Body, TEXT("leaseId"));
		if (Given.IsEmpty() || !LeaseLive() || Given != LeaseId)
		{
			Done(Respond(409, Error(NeedsLease(Given.IsEmpty() ? TEXT("this command needs the session lease") : TEXT("the lease is stale")))));
			return;
		}
	}

	double WaitMs = 0;
	ArgNumber(Body, TEXT("waitMs"), WaitMs);
	WaitMs = FMath::Clamp(WaitMs, 0.0, static_cast<double>(MaxWaitMs));

	const TSharedPtr<FJsonObject>* ArgsField = nullptr;
	const TSharedPtr<FJsonObject> Args = Body->TryGetObjectField(TEXT("args"), ArgsField) ? *ArgsField : MakeShared<FJsonObject>();
	const double Began = FPlatformTime::Seconds();
	TOptional<FFail> Fail;
	FResult Result;
	Deferred.Reset();
	if (GameWorld() == nullptr && CommandName != TEXT("harness.mark"))
	{
		Fail = Failure(412, TEXT("precondition_failed"), TEXT("no game world yet"), true);
	}
	else
	{
		Result = Command->Run(Args, Fail);
	}

	const FString JobName = FString::Printf(TEXT("j%d"), ++JobCount);
	if (!RequestId.IsEmpty())
	{
		RequestIds.Add(RequestId, TPair<FString, FString>(CommandName, JobName));
		RequestOrder.Add(RequestId);
		if (RequestOrder.Num() > RequestIdsKept)
		{
			RequestIds.Remove(RequestOrder[0]);
			RequestOrder.RemoveAt(0);
		}
	}

	if (!Fail.IsSet() && Deferred.IsSet())
	{
		// The command goes on: a held key until its release, a capture until the next frame.
		FRunning Job = MoveTemp(Deferred.GetValue());
		Deferred.Reset();
		Job.Id = JobName;
		Job.Began = Began;
		Job.Deadline = Began + Timeout / 1000.0;
		const bool bWantsFrame = static_cast<bool>(Job.OnFrame);
		Running.Add(MoveTemp(Job));
		const TSharedRef<FJsonObject> Meta = MakeShared<FJsonObject>();
		Meta->SetStringField(TEXT("id"), JobName);
		Meta->SetStringField(TEXT("state"), TEXT("running"));
		const TSharedRef<FJsonObject> Envelope = MakeShared<FJsonObject>();
		Envelope->SetBoolField(TEXT("ok"), true);
		Envelope->SetObjectField(TEXT("job"), Meta);
		StoreJob(JobName, Envelope);
		if (bWantsFrame)
		{
			AskFrame(false);
		}
		if (WaitMs <= 0)
		{
			Done(Respond(202, Envelope));
		}
		else
		{
			FJobWait Wait;
			Wait.Id = JobName;
			Wait.Done = Done;
			Wait.Until = FPlatformTime::Seconds() + WaitMs / 1000.0;
			JobWaits.Add(MoveTemp(Wait));
		}
		return;
	}
	Deferred.Reset();

	const TSharedRef<FJsonObject> Job = MakeShared<FJsonObject>();
	Job->SetStringField(TEXT("id"), JobName);
	Job->SetStringField(TEXT("state"), Fail.IsSet() ? TEXT("failed") : TEXT("done"));
	Job->SetNumberField(TEXT("ms"), Round((FPlatformTime::Seconds() - Began) * 1000.0, 1.0));
	const TSharedRef<FJsonObject> Envelope = Fail.IsSet() ? Error(Fail.GetValue()) : Ok(Result);
	Envelope->SetObjectField(TEXT("job"), Job);
	StoreJob(JobName, Envelope, Fail.IsSet() ? Fail->Status : 200);
	Done(Respond(Fail.IsSet() ? Fail->Status : 200, Envelope));
}

void FServer::StoreJob(const FString& Id, const TSharedRef<FJsonObject>& Envelope, int32 Status)
{
	JobCodes.Add(Id, Status);
	if (!Jobs.Contains(Id))
	{
		JobOrder.Add(Id);
	}
	Jobs.Add(Id, Envelope);
	while (JobOrder.Num() > JobsKept)
	{
		const FString Oldest = JobOrder[0];
		if (Running.ContainsByPredicate([&Oldest](const FRunning& Job) { return Job.Id == Oldest; }))
		{
			break;                                   // a running job keeps its envelope until it ends
		}
		Jobs.Remove(Oldest);
		JobCodes.Remove(Oldest);
		JobOrder.RemoveAt(0);
	}
}

void FServer::FinishJob(int32 Index, const FResult& Result, const TOptional<FFail>& Fail, const TCHAR* State)
{
	FRunning Job = MoveTemp(Running[Index]);
	Running.RemoveAt(Index);
	if (Job.ReleaseKey.IsValid())
	{
		UWorld* World = GameWorld();
		if (APlayerController* Controller = World != nullptr ? World->GetFirstPlayerController() : nullptr)
		{
			Controller->InputKey(FInputKeyEventArgs::CreateSimulated(Job.ReleaseKey, IE_Released, 0.0f));
		}
		Held.RemoveAll([&Job](const FHeld& Down) { return Down.Key == Job.ReleaseKey; });
	}
	int32 Status = 200;
	TSharedRef<FJsonObject> Envelope = Ok(Result);
	if (Fail.IsSet())
	{
		FFail Ended = Fail.GetValue();
		Ended.Data = MakeShared<FJsonObject>();
		Ended.Data->SetStringField(TEXT("jobId"), Job.Id);
		Envelope = Error(Ended);
		Status = Ended.Status;
	}
	const TSharedRef<FJsonObject> Meta = MakeShared<FJsonObject>();
	Meta->SetStringField(TEXT("id"), Job.Id);
	Meta->SetStringField(TEXT("state"), State);
	Meta->SetNumberField(TEXT("ms"), Round((FPlatformTime::Seconds() - Job.Began) * 1000.0, 1.0));
	Envelope->SetObjectField(TEXT("job"), Meta);
	StoreJob(Job.Id, Envelope, Status);
	AnswerJobWaits(Job.Id, Status, Envelope);
}

void FServer::AnswerJobWaits(const FString& Id, int32 Status, const TSharedRef<FJsonObject>& Envelope)
{
	for (int32 I = JobWaits.Num() - 1; I >= 0; --I)
	{
		if (JobWaits[I].Id == Id)
		{
			const FHttpResultCallback Done = JobWaits[I].Done;
			JobWaits.RemoveAt(I);
			Done(Respond(Status, Envelope));
		}
	}
}

void FServer::CancelJobs(bool bInputOnly, const TCHAR* State, const FFail& Why)
{
	for (int32 I = Running.Num() - 1; I >= 0; --I)
	{
		if (!bInputOnly || Running[I].bEndsWithLease)
		{
			FinishJob(I, nullptr, Why, State);
		}
	}
}

void FServer::TickJobs(double Now)
{
	for (int32 I = Running.Num() - 1; I >= 0; --I)
	{
		if (Running[I].EndsAt > 0.0 && Now >= Running[I].EndsAt)
		{
			const FResult Result = Running[I].Result;
			FinishJob(I, Result, TOptional<FFail>(), TEXT("done"));
		}
		else if (Now >= Running[I].Deadline)
		{
			FinishJob(I, nullptr, Failure(504, TEXT("timeout"), TEXT("the job passed its deadline; its input was released")), TEXT("timeout"));
		}
	}
	for (int32 I = JobWaits.Num() - 1; I >= 0; --I)
	{
		if (Now >= JobWaits[I].Until)
		{
			const FJobWait Wait = JobWaits[I];
			JobWaits.RemoveAt(I);
			if (const TSharedPtr<FJsonObject>* Envelope = Jobs.Find(Wait.Id))
			{
				Wait.Done(Respond(202, (*Envelope).ToSharedRef()));
			}
			else
			{
				Wait.Done(Respond(404, Error(Failure(404, TEXT("not_found"), TEXT("no such job")))));
			}
		}
	}
	if (FrameAskedAt > 0.0 && Now - FrameAskedAt > FrameWaitS)
	{
		// No frame came (a minimized window draws none): everyone waiting on one gets unavailable.
		StopAskingFrame();
		FScreenshotRequest::Reset();
		const FFail NoFrame = Failure(503, TEXT("unavailable"), TEXT("no frame within 3 s"), true);
		TArray<FShotWait> Shots = MoveTemp(ShotWaits);
		ShotWaits.Reset();
		for (const FShotWait& Shot : Shots)
		{
			Shot.Done(Respond(503, Error(NoFrame)));
		}
		for (int32 I = Running.Num() - 1; I >= 0; --I)
		{
			if (Running[I].OnFrame)
			{
				FinishJob(I, nullptr, NoFrame, TEXT("failed"));
			}
		}
	}
}

bool FServer::LeaseLive() const
{
	return !LeaseId.IsEmpty() && FPlatformTime::Seconds() <= LeaseUntil;
}

void FServer::EndLease()
{
	LeaseId.Reset();
	LeaseOwner.Reset();
	LastLeaseEnd = FPlatformTime::Seconds();
	// A job that drives input goes on only while the lease it was called under lives.
	CancelJobs(true, TEXT("cancelled"), Failure(200, TEXT("cancelled"), TEXT("the lease it was called under ended")));
	ReleaseInput();
	if (bTimeScaled)
	{
		if (UWorld* World = GameWorld())
		{
			UGameplayStatics::SetGlobalTimeDilation(World, 1.0f);
		}
		bTimeScaled = false;
	}
}

TSharedRef<FJsonObject> FServer::LeaseResult(double ExpiresInMs) const
{
	const TSharedRef<FJsonObject> Current = MakeShared<FJsonObject>();
	Current->SetStringField(TEXT("id"), LeaseId);
	Current->SetStringField(TEXT("owner"), LeaseOwner);
	Current->SetNumberField(TEXT("expiresInMs"), ExpiresInMs);
	const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
	Result->SetObjectField(TEXT("lease"), Current);
	return Result;
}

void FServer::Lease(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done)
{
	const FString Op = Arg(Body, TEXT("op"));
	const FString Owner = Arg(Body, TEXT("owner")).Left(64);
	const FString Given = Arg(Body, TEXT("leaseId"));
	const double Now = FPlatformTime::Seconds();
	const double Ttl = Active()->LeaseTtlMs / 1000.0;
	if (!LeaseId.IsEmpty() && Now > LeaseUntil)
	{
		EndLease();
		Emit(TEXT("harness.lease_expired"), MakeShared<FJsonObject>());
	}
	if (Op == TEXT("acquire"))
	{
		if (LeaseLive())
		{
			Done(Respond(409, Error(Failure(409, TEXT("conflict"), TEXT("another holder has the lease"), true))));
			return;
		}
		LeaseId = FString::Printf(TEXT("L%d"), ++LeaseCount);
		LeaseOwner = Owner.IsEmpty() ? FString(TEXT("rp")) : Owner;
		LeaseUntil = Now + Ttl;
		Done(Respond(200, Ok(LeaseResult(Active()->LeaseTtlMs))));
	}
	else if (Op == TEXT("renew"))
	{
		if (!LeaseLive() || Given != LeaseId)
		{
			Done(Respond(409, Error(Failure(409, TEXT("conflict"), TEXT("the lease is stale")))));
			return;
		}
		LeaseUntil = Now + Ttl;
		Done(Respond(200, Ok(LeaseResult(Active()->LeaseTtlMs))));
	}
	else if (Op == TEXT("release"))
	{
		if (Given.IsEmpty() || Given != LeaseId)
		{
			Done(Respond(409, Error(Failure(409, TEXT("conflict"), TEXT("that lease isn't held")))));
			return;
		}
		const TSharedRef<FJsonObject> Result = LeaseResult(0);
		EndLease();
		Done(Respond(200, Ok(Result)));
	}
	else
	{
		Done(Respond(400, Error(Failure(400, TEXT("invalid_request"), TEXT("op is acquire, renew or release")))));
	}
}

void FServer::Quit(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done)
{
	if (!LeaseLive() || Arg(Body, TEXT("leaseId")) != LeaseId)
	{
		Done(Respond(409, Error(NeedsLease(TEXT("quit needs the current lease")))));
		return;
	}
	ReleaseInput();
	QuitAt = FPlatformTime::Seconds() + 0.25;
	const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
	Result->SetBoolField(TEXT("quitting"), true);
	Done(Respond(202, Ok(Result)));
}

// ---- events and logs --------------------------------------------------------------------------------------------

void FServer::Emit(const FString& Kind, const TSharedRef<FJsonObject>& Data)
{
	const TSharedRef<FJsonObject> Event = MakeShared<FJsonObject>();
	Event->SetNumberField(TEXT("seq"), static_cast<double>(++EventSeq));
	Event->SetNumberField(TEXT("t"), Round(FPlatformTime::Seconds() - StartedAt, 1000.0));
	Event->SetStringField(TEXT("wall"), IsoUtcNow());
	Event->SetNumberField(TEXT("frame"), static_cast<double>(GFrameCounter));
	if (UWorld* World = GameWorld())
	{
		Event->SetNumberField(TEXT("gt"), Round(World->GetTimeSeconds(), 1000.0));
	}
	else
	{
		Event->SetField(TEXT("gt"), MakeShared<FJsonValueNull>());
	}
	Event->SetStringField(TEXT("kind"), Kind);
	Event->SetObjectField(TEXT("data"), Data);
	EventRing.Add(Event);
	if (EventRing.Num() > EventRingSize + 512)
	{
		EventRing.RemoveAt(0, EventRing.Num() - EventRingSize);
	}
	EventLines += ToJson(Event) + TEXT("\n");
}

TSharedRef<FJsonObject> FServer::EventsSince(int64 After, const TArray<FString>& Kinds, int32 Limit) const
{
	TArray<TSharedPtr<FJsonValue>> List;
	int64 Next = After;
	const int64 Oldest = EventRing.Num() > 0 ? static_cast<int64>(EventRing[0]->GetNumberField(TEXT("seq"))) : EventSeq + 1;
	for (const TSharedPtr<FJsonObject>& Event : EventRing)
	{
		const int64 Seq = static_cast<int64>(Event->GetNumberField(TEXT("seq")));
		if (Seq <= After)
		{
			continue;
		}
		Next = Seq;
		if (Kinds.Num() == 0 || Kinds.Contains(Event->GetStringField(TEXT("kind"))))
		{
			List.Add(MakeShared<FJsonValueObject>(Event));
			if (List.Num() >= Limit)
			{
				break;
			}
		}
	}
	const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
	Result->SetArrayField(TEXT("events"), List);
	Result->SetNumberField(TEXT("next"), static_cast<double>(Next));
	Result->SetNumberField(TEXT("dropped"), static_cast<double>(FMath::Max<int64>(0, Oldest - After - 1)));
	return Result;
}

void FServer::Events(const TMap<FString, FString>& Query, const FHttpResultCallback& Done)
{
	FWait Wait;
	Wait.After = Query.Contains(TEXT("after")) ? FCString::Atoi64(*Query[TEXT("after")]) : 0;
	Wait.Limit = Query.Contains(TEXT("limit")) ? FMath::Clamp(FCString::Atoi(*Query[TEXT("limit")]), 1, 2000) : 500;
	if (Query.Contains(TEXT("kinds")))
	{
		Query[TEXT("kinds")].ParseIntoArray(Wait.Kinds, TEXT(","), true);
	}
	const int32 WaitMs = Query.Contains(TEXT("waitMs")) ? FMath::Clamp(FCString::Atoi(*Query[TEXT("waitMs")]), 0, MaxWaitMs) : 0;
	const TSharedRef<FJsonObject> Found = EventsSince(Wait.After, Wait.Kinds, Wait.Limit);
	if (WaitMs == 0 || Found->GetArrayField(TEXT("events")).Num() > 0)
	{
		Done(Respond(200, Ok(Found)));
		return;
	}
	// A long poll: the answer waits here until an event comes or the wait runs out; Tick answers it.
	Wait.Done = Done;
	Wait.Until = FPlatformTime::Seconds() + WaitMs / 1000.0;
	Waits.Add(MoveTemp(Wait));
}

void FServer::AnswerWaits(bool bAll)
{
	const double Now = FPlatformTime::Seconds();
	for (int32 I = Waits.Num() - 1; I >= 0; --I)
	{
		const TSharedRef<FJsonObject> Found = EventsSince(Waits[I].After, Waits[I].Kinds, Waits[I].Limit);
		if (bAll || Now >= Waits[I].Until || Found->GetArrayField(TEXT("events")).Num() > 0)
		{
			Waits[I].Done(Respond(200, Ok(Found)));
			Waits.RemoveAt(I);
		}
	}
}

void FServer::DrainLogs()
{
	if (!LogCapture.IsValid())
	{
		return;
	}
	for (FLogCapture::FLine& Line : LogCapture->Take())
	{
		const uint32 Sig = Fnv1a(Line.Level + TEXT("|") + Line.Category + TEXT("|") + SigText(Line.Text));
		const FString SigHex = FString::Printf(TEXT("%08x"), Sig);
		const TSharedRef<FJsonObject> Record = MakeShared<FJsonObject>();
		Record->SetNumberField(TEXT("seq"), static_cast<double>(++LogSeq));
		Record->SetNumberField(TEXT("t"), Round(Line.T - StartedAt, 1000.0));
		Record->SetNumberField(TEXT("frame"), static_cast<double>(Line.Frame));
		Record->SetStringField(TEXT("level"), Line.Level);
		Record->SetStringField(TEXT("source"), Line.Category);
		Record->SetField(TEXT("plugin"), MakeShared<FJsonValueNull>());
		Record->SetStringField(TEXT("sig"), SigHex);
		Record->SetStringField(TEXT("text"), Line.Text);
		Record->SetField(TEXT("stack"), MakeShared<FJsonValueNull>());
		Record->SetNumberField(TEXT("repeat"), 1);
		LogRing.Add(Record);
		if (LogRing.Num() > LogRingSize + 256)
		{
			LogRing.RemoveAt(0, LogRing.Num() - LogRingSize);
		}
		LogLines += ToJson(Record) + TEXT("\n");
		int32& Count = SigCounts.FindOrAdd(Sig);
		if (++Count == 1 && Levels::Rank(Line.Level) >= 4)
		{
			const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
			Data->SetStringField(TEXT("sig"), SigHex);
			Data->SetStringField(TEXT("level"), Line.Level);
			Data->SetStringField(TEXT("source"), Line.Category);
			Data->SetStringField(TEXT("text"), Line.Text.Left(300));
			Emit(TEXT("log.new_error"), Data);
		}
	}
}

void FServer::Logs(const TMap<FString, FString>& Query, const FHttpResultCallback& Done) const
{
	const int64 After = Query.Contains(TEXT("after")) ? FCString::Atoi64(*Query[TEXT("after")]) : 0;
	const int32 Limit = Query.Contains(TEXT("limit")) ? FMath::Clamp(FCString::Atoi(*Query[TEXT("limit")]), 1, 2000) : 500;
	const int32 MinRank = Query.Contains(TEXT("min")) ? Levels::Rank(Query[TEXT("min")]) : 1;
	const FString OnlySig = Query.Contains(TEXT("sig")) ? Query[TEXT("sig")] : FString();
	TArray<TSharedPtr<FJsonValue>> List;
	TMap<FString, int32> Counts;
	int64 Next = After;
	for (const TSharedPtr<FJsonObject>& Record : LogRing)
	{
		Counts.FindOrAdd(Record->GetStringField(TEXT("level")))++;
		const int64 Seq = static_cast<int64>(Record->GetNumberField(TEXT("seq")));
		if (Seq <= After || List.Num() >= Limit)
		{
			continue;
		}
		Next = Seq;
		if (Levels::Rank(Record->GetStringField(TEXT("level"))) >= MinRank
			&& (OnlySig.IsEmpty() || Record->GetStringField(TEXT("sig")) == OnlySig))
		{
			List.Add(MakeShared<FJsonValueObject>(Record));
		}
	}
	const TSharedRef<FJsonObject> CountObject = MakeShared<FJsonObject>();
	for (const TPair<FString, int32>& Pair : Counts)
	{
		CountObject->SetNumberField(Pair.Key, Pair.Value);
	}
	const TSharedRef<FJsonObject> Summary = MakeShared<FJsonObject>();
	Summary->SetObjectField(TEXT("counts"), CountObject);
	const TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
	Result->SetArrayField(TEXT("logs"), List);
	Result->SetNumberField(TEXT("next"), static_cast<double>(Next));
	const int64 Oldest = LogRing.Num() > 0 ? static_cast<int64>(LogRing[0]->GetNumberField(TEXT("seq"))) : LogSeq + 1;
	Result->SetNumberField(TEXT("dropped"), static_cast<double>(FMath::Max<int64>(0, Oldest - After - 1)));
	Result->SetObjectField(TEXT("summary"), Summary);
	Done(Respond(200, Ok(Result)));
}

/** Scalar game properties of the game state and game mode: a change of one is a state.changed event. */
void FServer::WatchState()
{
	UWorld* World = GameWorld();
	if (World == nullptr)
	{
		return;
	}
	TArray<TPair<FString, UObject*>> Objects;
	Objects.Add(TPair<FString, UObject*>(TEXT("gamestate"), World->GetGameState()));
	Objects.Add(TPair<FString, UObject*>(TEXT("gamemode"), World->GetAuthGameMode()));
	for (const TPair<FString, UObject*>& Pair : Objects)
	{
		if (Pair.Value == nullptr)
		{
			continue;
		}
		for (TFieldIterator<FProperty> It(Pair.Value->GetClass()); It; ++It)
		{
			FProperty* Property = *It;
			if (IsEngineClass(Property->GetOwnerClass()))
			{
				continue;
			}
			const bool bScalar = Property->IsA<FBoolProperty>() || Property->IsA<FByteProperty>() || Property->IsA<FEnumProperty>()
				|| Property->IsA<FIntProperty>() || Property->IsA<FNameProperty>() || Property->IsA<FStrProperty>();
			if (!bScalar)
			{
				continue;
			}
			FString Value;
			Property->ExportTextItem_Direct(Value, Property->ContainerPtrToValuePtr<void>(Pair.Value), nullptr, nullptr, PPF_None);
			const FString Key = Pair.Key + TEXT(".") + Property->GetName();
			const FString* Was = Watched.Find(Key);
			if (Was != nullptr && *Was != Value)
			{
				const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
				Data->SetStringField(TEXT("object"), Pair.Key);
				Data->SetStringField(TEXT("prop"), Property->GetName());
				Data->SetStringField(TEXT("value"), Value.Left(300));
				Data->SetStringField(TEXT("was"), Was->Left(300));
				Emit(TEXT("state.changed"), Data);
			}
			Watched.Add(Key, Value);
		}
	}
}

// ---- pictures ---------------------------------------------------------------------------------------------------

// A frame comes only through the engine's screenshot path: ProcessScreenShots runs after the viewport is drawn, while
// its render target is still there. ReadPixels outside the draw finds no render target in a packaged game: it hits
// an ensure (which writes a crash report) and gives black.
void FServer::AskFrame(bool bShowUI)
{
	if (FrameAskedAt > 0.0)
	{
		return;                                      // one frame answers everyone waiting
	}
	ShotHandle = UGameViewportClient::OnScreenshotCaptured().AddRaw(this, &FServer::FrameTaken);
	HdrShotHandle = UGameViewportClient::OnHDRScreenshotCaptured().AddRaw(this, &FServer::HdrFrameTaken);
	// A bound delegate gets the picture instead of a file; the fixed name skips the engine's search for a free one.
	FScreenshotRequest::RequestScreenshot(TEXT("RunPilotFrame"), bShowUI, false);
	FrameAskedAt = FPlatformTime::Seconds();
}

void FServer::StopAskingFrame()
{
	UGameViewportClient::OnScreenshotCaptured().Remove(ShotHandle);
	UGameViewportClient::OnHDRScreenshotCaptured().Remove(HdrShotHandle);
	ShotHandle.Reset();
	HdrShotHandle.Reset();
	FrameAskedAt = 0.0;
}

void FServer::HdrFrameTaken(int32 Width, int32 Height, const TArray<FLinearColor>& Pixels)
{
	TArray<FColor> Plain;
	Plain.Reserve(Pixels.Num());
	for (const FLinearColor& Pixel : Pixels)
	{
		Plain.Add(Pixel.ToFColor(true));
	}
	FrameTaken(Width, Height, Plain);
}

void FServer::FrameTaken(int32 Width, int32 Height, const TArray<FColor>& Pixels)
{
	if (FrameAskedAt <= 0.0)
	{
		return;                                      // not ours: the game's own screenshot raced ours
	}
	StopAskingFrame();
	if (Width <= 0 || Height <= 0 || Pixels.Num() != Width * Height)
	{
		FrameAskedAt = FPlatformTime::Seconds() - FrameWaitS - 1.0;    // the next tick answers unavailable
		return;
	}
	UWorld* World = GameWorld();
	TArray<FShotWait> Shots = MoveTemp(ShotWaits);
	ShotWaits.Reset();
	for (const FShotWait& Shot : Shots)
	{
		TArray<uint8> Jpeg;
		int32 OutWidth = 0;
		int32 OutHeight = 0;
		double Brightness = 0.0;
		if (!Encode(Pixels, Width, Height, Shot.MaxWidth, Shot.Quality, Jpeg, OutWidth, OutHeight, Brightness))
		{
			Shot.Done(Respond(500, Error(Failure(500, TEXT("internal"), TEXT("the frame couldn't be encoded")))));
			continue;
		}
		TUniquePtr<FHttpServerResponse> Response = FHttpServerResponse::Create(MoveTemp(Jpeg), TEXT("image/jpeg"));
		Response->Code = EHttpServerResponseCodes::Ok;
		AddHeader(*Response, TEXT("Cache-Control"), TEXT("no-store"));
		AddHeader(*Response, TEXT("X-Content-Type-Options"), TEXT("nosniff"));
		AddHeader(*Response, TEXT("X-Frame"), FString::Printf(TEXT("%llu"), static_cast<unsigned long long>(GFrameCounter)));
		AddHeader(*Response, TEXT("X-Game-Time"), FString::Printf(TEXT("%.3f"), World != nullptr ? World->GetTimeSeconds() : 0.0));
		AddHeader(*Response, TEXT("X-Capture-Path"), TEXT("screenshot"));
		AddHeader(*Response, TEXT("X-Brightness"), FString::Printf(TEXT("%.1f"), Brightness));
		AddHeader(*Response, TEXT("X-Main-Ms"), FString::Printf(TEXT("%.1f"), (FPlatformTime::Seconds() - Shot.Began) * 1000.0));
		Shot.Done(MoveTemp(Response));
	}
	for (int32 I = Running.Num() - 1; I >= 0; --I)
	{
		if (Running[I].OnFrame)
		{
			TOptional<FFail> Fail;
			const FResult Result = Running[I].OnFrame(Pixels, Width, Height, Fail);
			FinishJob(I, Result, Fail, Fail.IsSet() ? TEXT("failed") : TEXT("done"));
		}
	}
}

bool FServer::Encode(TArray<FColor> Pixels, int32 Width, int32 Height, int32 MaxWidth, int32 Quality, TArray<uint8>& Jpeg,
	int32& OutWidth, int32& OutHeight, double& Brightness)
{
	if (Width <= 0 || Height <= 0 || Pixels.Num() != Width * Height)
	{
		return false;
	}
	if (Width > MaxWidth)
	{
		const int32 NewHeight = FMath::Max(1, Height * MaxWidth / Width);
		TArray<FColor> Smaller;
		Smaller.SetNumUninitialized(MaxWidth * NewHeight);
		FImageUtils::ImageResize(Width, Height, Pixels, MaxWidth, NewHeight, Smaller, false, true);
		Pixels = MoveTemp(Smaller);
		Width = MaxWidth;
		Height = NewHeight;
	}
	double Sum = 0.0;
	for (FColor& Pixel : Pixels)
	{
		Pixel.A = 255;
		Sum += (Pixel.R + Pixel.G + Pixel.B) / 3.0;
	}
	Brightness = Round(Sum / FMath::Max(1, Pixels.Num()), 10.0);
	IImageWrapperModule& Images = FModuleManager::LoadModuleChecked<IImageWrapperModule>(TEXT("ImageWrapper"));
	const TSharedPtr<IImageWrapper> Writer = Images.CreateImageWrapper(EImageFormat::JPEG);
	if (!Writer.IsValid() || !Writer->SetRaw(Pixels.GetData(), Pixels.Num() * sizeof(FColor), Width, Height, ERGBFormat::BGRA, 8))
	{
		return false;
	}
	const TArray64<uint8> Compressed = Writer->GetCompressed(Quality);
	Jpeg.SetNumUninitialized(static_cast<int32>(Compressed.Num()));
	FMemory::Memcpy(Jpeg.GetData(), Compressed.GetData(), Compressed.Num());
	OutWidth = Width;
	OutHeight = Height;
	return Jpeg.Num() > 0;
}

void FServer::Capture(const TMap<FString, FString>& Query, const FHttpResultCallback& Done)
{
	const FString SizeName = Query.Contains(TEXT("size")) ? Query[TEXT("size")] : FString(TEXT("m"));
	FShotWait Shot;
	Shot.Done = Done;
	Shot.MaxWidth = SizeName == TEXT("s") ? 480 : SizeName == TEXT("l") ? 1920 : 960;
	Shot.Quality = Query.Contains(TEXT("q")) ? FMath::Clamp(FCString::Atoi(*Query[TEXT("q")]), 1, 100) : 80;
	Shot.Began = FPlatformTime::Seconds();
	ShotWaits.Add(MoveTemp(Shot));
	AskFrame(Query.Contains(TEXT("hud")) && Query[TEXT("hud")] == TEXT("1"));
}

// ---- input ------------------------------------------------------------------------------------------------------

void FServer::ReleaseInput()
{
	UWorld* World = GameWorld();
	APlayerController* Controller = World != nullptr ? World->GetFirstPlayerController() : nullptr;
	if (Controller != nullptr)
	{
		for (const FHeld& Down : Held)
		{
			Controller->InputKey(FInputKeyEventArgs::CreateSimulated(Down.Key, IE_Released, 0.0f));
		}
	}
	Held.Reset();
}

// ---- commands ---------------------------------------------------------------------------------------------------

void FServer::Register(const FString& Name, const FString& Summary, bool bMutates, TArray<TPair<FString, FString>> ArgSpec, FRun Run)
{
	FCommand Command;
	Command.Name = Name;
	Command.Summary = Summary;
	Command.bMutates = bMutates;
	Command.Args = MoveTemp(ArgSpec);
	Command.Run = MoveTemp(Run);
	Commands.Add(Name, MoveTemp(Command));
	CommandOrder.Add(Name);
}

void FServer::RegisterCommands()
{
	using FArg = TPair<FString, FString>;

	Register(TEXT("game.status"), TEXT("Map, net mode, frame, time scale, focus, held keys and the player's pawn"), false, {},
		[this](const TSharedPtr<FJsonObject>&, TOptional<FFail>&) -> FResult
		{
			UWorld* World = GameWorld();
			const TSharedRef<FJsonObject> R = Health();
			R->SetStringField(TEXT("netMode"), World->GetNetMode() == NM_Standalone ? TEXT("standalone") : TEXT("networked"));
			R->SetNumberField(TEXT("gameTime"), Round(World->GetTimeSeconds(), 1000.0));
			APlayerController* Controller = World->GetFirstPlayerController();
			APawn* Pawn = Controller != nullptr ? Controller->GetPawn() : nullptr;
			if (Pawn != nullptr)
			{
				const FRotator View = Controller->GetControlRotation();
				const TSharedRef<FJsonObject> P = MakeShared<FJsonObject>();
				P->SetStringField(TEXT("class"), Pawn->GetClass()->GetName());
				P->SetArrayField(TEXT("pos"), Vec(Pawn->GetActorLocation()));
				P->SetArrayField(TEXT("velocity"), Vec(Pawn->GetVelocity()));
				P->SetNumberField(TEXT("yaw"), Round(View.Yaw));
				P->SetNumberField(TEXT("pitch"), Round(View.Pitch));
				R->SetObjectField(TEXT("pawn"), P);
			}
			else
			{
				R->SetField(TEXT("pawn"), MakeShared<FJsonValueNull>());
			}
			TArray<TSharedPtr<FJsonValue>> Keys;
			for (const FHeld& Down : Held)
			{
				Keys.Add(MakeShared<FJsonValueString>(Down.Key.ToString()));
			}
			R->SetArrayField(TEXT("heldKeys"), Keys);
			return R;
		});

	Register(TEXT("state.get"), TEXT("The game's own properties of its game state, game mode, pawn, controller or HUD"), false,
		{ FArg(TEXT("sections"), TEXT("string[]?")), FArg(TEXT("props"), TEXT("string[]?")), FArg(TEXT("all"), TEXT("bool?")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			UWorld* World = GameWorld();
			TArray<FString> Sections = ArgList(Args, TEXT("sections"));
			if (Sections.Num() == 0)
			{
				Sections.Add(TEXT("gamestate"));
				Sections.Add(TEXT("pawn"));
			}
			const TArray<FString> Only = ArgList(Args, TEXT("props"));
			bool bAll = false;
			Args->TryGetBoolField(TEXT("all"), bAll);
			APlayerController* Controller = World->GetFirstPlayerController();
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			for (const FString& Section : Sections)
			{
				UObject* Object = nullptr;
				if (Section == TEXT("gamestate")) { Object = World->GetGameState(); }
				else if (Section == TEXT("gamemode")) { Object = World->GetAuthGameMode(); }
				else if (Section == TEXT("pawn")) { Object = Controller != nullptr ? Controller->GetPawn() : nullptr; }
				else if (Section == TEXT("controller")) { Object = Controller; }
				else if (Section == TEXT("hud")) { Object = Controller != nullptr ? Controller->GetHUD() : nullptr; }
				else
				{
					Fail = Failure(400, TEXT("invalid_request"), TEXT("sections are gamestate, gamemode, pawn, controller and hud"));
					return nullptr;
				}
				if (Object == nullptr)
				{
					R->SetField(Section, MakeShared<FJsonValueNull>());
					continue;
				}
				const TSharedRef<FJsonObject> Out = Reflect(Object, Only, bAll);
				if (const AActor* Actor = Cast<AActor>(Object))
				{
					Out->SetArrayField(TEXT("pos"), Vec(Actor->GetActorLocation()));
				}
				R->SetObjectField(Section, Out);
			}
			return R;
		});

	Register(TEXT("actors.find"), TEXT("Actors by tag, class or name: where they are and whether they are hidden"), false,
		{ FArg(TEXT("tag"), TEXT("string?")), FArg(TEXT("class"), TEXT("string?")), FArg(TEXT("name"), TEXT("string?")), FArg(TEXT("limit"), TEXT("integer?")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			const FString Tag = Arg(Args, TEXT("tag"));
			const FString ClassPart = Arg(Args, TEXT("class"));
			const FString NamePart = Arg(Args, TEXT("name"));
			double LimitArg = 50;
			ArgNumber(Args, TEXT("limit"), LimitArg);
			const int32 Limit = FMath::Clamp(static_cast<int32>(LimitArg), 1, 500);
			if (Tag.IsEmpty() && ClassPart.IsEmpty() && NamePart.IsEmpty())
			{
				Fail = Failure(400, TEXT("invalid_request"), TEXT("give a tag, a class or a name"));
				return nullptr;
			}
			TArray<TSharedPtr<FJsonValue>> List;
			int32 Matched = 0;
			for (TActorIterator<AActor> It(GameWorld()); It; ++It)
			{
				AActor* Actor = *It;
				if ((!Tag.IsEmpty() && !Actor->ActorHasTag(FName(*Tag)))
					|| (!ClassPart.IsEmpty() && !Actor->GetClass()->GetName().Contains(ClassPart))
					|| (!NamePart.IsEmpty() && !Actor->GetName().Contains(NamePart)))
				{
					continue;
				}
				if (++Matched > Limit)
				{
					continue;
				}
				const TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
				Item->SetStringField(TEXT("name"), Actor->GetName());
				Item->SetStringField(TEXT("class"), Actor->GetClass()->GetName());
				Item->SetArrayField(TEXT("pos"), Vec(Actor->GetActorLocation()));
				Item->SetBoolField(TEXT("hidden"), Actor->IsHidden());
				TArray<TSharedPtr<FJsonValue>> Tags;
				for (const FName& ActorTag : Actor->Tags)
				{
					Tags.Add(MakeShared<FJsonValueString>(ActorTag.ToString()));
				}
				Item->SetArrayField(TEXT("tags"), Tags);
				List.Add(MakeShared<FJsonValueObject>(Item));
			}
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			R->SetArrayField(TEXT("actors"), List);
			R->SetNumberField(TEXT("matched"), Matched);
			return R;
		});

	Register(TEXT("harness.mark"), TEXT("A named mark in the event stream"), false, { FArg(TEXT("name"), TEXT("string")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			const FString MarkName = Arg(Args, TEXT("name"));
			if (!IsName(MarkName))
			{
				Fail = Failure(400, TEXT("invalid_request"), TEXT("name must match ^[a-z0-9][a-z0-9-]{0,39}$"));
				return nullptr;
			}
			const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
			Data->SetStringField(TEXT("name"), MarkName);
			Emit(TEXT("harness.mark"), Data);
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			R->SetNumberField(TEXT("seq"), static_cast<double>(EventSeq));
			R->SetNumberField(TEXT("frame"), static_cast<double>(GFrameCounter));
			R->SetNumberField(TEXT("t"), Round(FPlatformTime::Seconds() - StartedAt, 1000.0));
			return R;
		});

	Register(TEXT("input.key"), TEXT("Presses, releases or taps a key inside the game (never the real keyboard)"), true,
		{ FArg(TEXT("key"), TEXT("string")), FArg(TEXT("action"), TEXT("string?")), FArg(TEXT("holdMs"), TEXT("integer?")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			const FKey Key(*Arg(Args, TEXT("key")));
			FString Action = Arg(Args, TEXT("action"));
			if (Action.IsEmpty())
			{
				Action = TEXT("tap");
			}
			double HoldMs = 120;
			ArgNumber(Args, TEXT("holdMs"), HoldMs);
			if (!Key.IsValid() || (Action != TEXT("press") && Action != TEXT("release") && Action != TEXT("tap")) || HoldMs < 10 || HoldMs > 10000)
			{
				Fail = Failure(400, TEXT("invalid_request"),
					TEXT("key is a key name such as W, E, SpaceBar or LeftMouseButton; action is press, release or tap; holdMs is 10 to 10000"));
				return nullptr;
			}
			APlayerController* Controller = GameWorld()->GetFirstPlayerController();
			if (Controller == nullptr)
			{
				Fail = Failure(412, TEXT("precondition_failed"), TEXT("no player controller"), true);
				return nullptr;
			}
			// A tap still holding this key ends now, without letting go: this call decides what the key does next.
			for (FRunning& Job : Running)
			{
				if (Job.ReleaseKey == Key)
				{
					Job.ReleaseKey = FKey();
					Job.EndsAt = FPlatformTime::Seconds();
				}
			}
			Held.RemoveAll([&Key](const FHeld& Down) { return Down.Key == Key; });
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			R->SetStringField(TEXT("key"), Key.ToString());
			R->SetStringField(TEXT("action"), Action);
			if (Action == TEXT("release"))
			{
				Controller->InputKey(FInputKeyEventArgs::CreateSimulated(Key, IE_Released, 0.0f));
				return R;
			}
			Controller->InputKey(FInputKeyEventArgs::CreateSimulated(Key, IE_Pressed, 1.0f));
			FHeld Down;
			Down.Key = Key;
			Held.Add(Down);
			if (Action == TEXT("tap"))
			{
				// The call's job holds the key for holdMs and ends with its release; the lease ending cancels it.
				R->SetNumberField(TEXT("holdMs"), HoldMs);
				FRunning Job;
				Job.EndsAt = FPlatformTime::Seconds() + HoldMs / 1000.0;
				Job.Result = R;
				Job.ReleaseKey = Key;
				Job.bEndsWithLease = true;
				Deferred = MoveTemp(Job);
			}
			return R;
		});

	Register(TEXT("input.release"), TEXT("Releases every key RunPilot holds"), true, {},
		[this](const TSharedPtr<FJsonObject>&, TOptional<FFail>&) -> FResult
		{
			const int32 Count = Held.Num();
			ReleaseInput();
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			R->SetNumberField(TEXT("released"), Count);
			return R;
		});

	Register(TEXT("view.look"), TEXT("Turns the player's view: to a yaw and pitch, or at the first actor with a tag"), true,
		{ FArg(TEXT("yaw"), TEXT("number?")), FArg(TEXT("pitch"), TEXT("number?")), FArg(TEXT("at"), TEXT("string?")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			APlayerController* Controller = GameWorld()->GetFirstPlayerController();
			if (Controller == nullptr)
			{
				Fail = Failure(412, TEXT("precondition_failed"), TEXT("no player controller"), true);
				return nullptr;
			}
			FRotator View = Controller->GetControlRotation();
			const FString At = Arg(Args, TEXT("at"));
			if (!At.IsEmpty())
			{
				AActor* Target = nullptr;
				for (TActorIterator<AActor> It(GameWorld()); It && Target == nullptr; ++It)
				{
					if (It->ActorHasTag(FName(*At)))
					{
						Target = *It;
					}
				}
				if (Target == nullptr)
				{
					Fail = Failure(412, TEXT("precondition_failed"), FString::Printf(TEXT("no actor has the tag %s"), *At.Left(64)));
					return nullptr;
				}
				FVector From = FVector::ZeroVector;
				if (Controller->PlayerCameraManager != nullptr)
				{
					From = Controller->PlayerCameraManager->GetCameraLocation();
				}
				else if (Controller->GetPawn() != nullptr)
				{
					From = Controller->GetPawn()->GetActorLocation();
				}
				View = (Target->GetActorLocation() - From).Rotation();
			}
			else
			{
				double Yaw = 0;
				double Pitch = 0;
				if (ArgNumber(Args, TEXT("yaw"), Yaw)) { View.Yaw = Yaw; }
				if (ArgNumber(Args, TEXT("pitch"), Pitch)) { View.Pitch = FMath::Clamp(Pitch, -89.0, 89.0); }
			}
			Controller->SetControlRotation(View);
			const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
			R->SetNumberField(TEXT("yaw"), Round(View.Yaw));
			R->SetNumberField(TEXT("pitch"), Round(View.Pitch));
			return R;
		});

	Register(TEXT("time.scale"), TEXT("Sets the game's time scale, 0.05 to 4; a lapsed lease sets it back to 1"), true,
		{ FArg(TEXT("value"), TEXT("number")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			double Value = 1.0;
			if (!ArgNumber(Args, TEXT("value"), Value) || Value < 0.05 || Value > 4.0)
			{
				Fail = Failure(400, TEXT("invalid_request"), TEXT("value is 0.05 to 4"));
				return nullptr;
			}
			UGameplayStatics::SetGlobalTimeDilation(GameWorld(), static_cast<float>(Value));
			bTimeScaled = !FMath::IsNearlyEqual(Value, 1.0);
			const TSharedRef<FJsonObject> Data = MakeShared<FJsonObject>();
			Data->SetNumberField(TEXT("value"), Value);
			Emit(TEXT("time.scale"), Data);
			return Data;
		});

	Register(TEXT("capture.save"), TEXT("Saves the current frame as frames\\<time>-<name>.jpg in the run folder"), false,
		{ FArg(TEXT("name"), TEXT("string")), FArg(TEXT("size"), TEXT("string?")) },
		[this](const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail) -> FResult
		{
			const FString FrameName = Arg(Args, TEXT("name"));
			if (!IsName(FrameName))
			{
				Fail = Failure(400, TEXT("invalid_request"), TEXT("name must match ^[a-z0-9][a-z0-9-]{0,39}$"));
				return nullptr;
			}
			const FString SizeName = Arg(Args, TEXT("size"));
			const int32 MaxWidth = SizeName == TEXT("s") ? 480 : SizeName == TEXT("m") ? 960 : 1920;
			// The job ends with the next frame the engine draws.
			FRunning Job;
			Job.OnFrame = [FrameName, MaxWidth](const TArray<FColor>& Pixels, int32 Width, int32 Height, TOptional<FFail>& FrameFail) -> FResult
			{
				TArray<uint8> Jpeg;
				int32 OutWidth = 0;
				int32 OutHeight = 0;
				double Brightness = 0.0;
				if (!Encode(Pixels, Width, Height, MaxWidth, 85, Jpeg, OutWidth, OutHeight, Brightness))
				{
					FrameFail = Failure(500, TEXT("internal"), TEXT("the frame couldn't be encoded"));
					return nullptr;
				}
				const FString File = FString::Printf(TEXT("frames/%s-%s.jpg"), *FDateTime::Now().ToString(TEXT("%H%M%S")), *FrameName);
				if (!FFileHelper::SaveArrayToFile(Jpeg, *(Active()->RunDir / File)))
				{
					FrameFail = Failure(500, TEXT("internal"), TEXT("the frame couldn't be written"));
					return nullptr;
				}
				const TSharedRef<FJsonObject> R = MakeShared<FJsonObject>();
				R->SetStringField(TEXT("path"), File);
				R->SetNumberField(TEXT("width"), OutWidth);
				R->SetNumberField(TEXT("height"), OutHeight);
				R->SetNumberField(TEXT("brightness"), Brightness);
				return R;
			};
			Deferred = MoveTemp(Job);
			return nullptr;
		});
}

// ---- envelopes --------------------------------------------------------------------------------------------------

TUniquePtr<FHttpServerResponse> FServer::Respond(int32 Status, const TSharedRef<FJsonObject>& Envelope)
{
	TUniquePtr<FHttpServerResponse> Response = FHttpServerResponse::Create(ToJson(Envelope), TEXT("application/json; charset=utf-8"));
	Response->Code = static_cast<EHttpServerResponseCodes>(Status);
	AddHeader(*Response, TEXT("Cache-Control"), TEXT("no-store"));
	AddHeader(*Response, TEXT("X-Content-Type-Options"), TEXT("nosniff"));
	return Response;
}

TSharedRef<FJsonObject> FServer::Ok(const TSharedPtr<FJsonObject>& Result)
{
	const TSharedRef<FJsonObject> Envelope = MakeShared<FJsonObject>();
	Envelope->SetBoolField(TEXT("ok"), true);
	Envelope->SetObjectField(TEXT("result"), Result.IsValid() ? Result : MakeShared<FJsonObject>());
	return Envelope;
}

TSharedRef<FJsonObject> FServer::Error(const FFail& Fail)
{
	const TSharedRef<FJsonObject> Body = MakeShared<FJsonObject>();
	Body->SetStringField(TEXT("kind"), Fail.Kind);
	Body->SetStringField(TEXT("message"), Fail.Message);
	Body->SetBoolField(TEXT("retryable"), Fail.bRetryable);
	Body->SetObjectField(TEXT("data"), Fail.Data.IsValid() ? Fail.Data : MakeShared<FJsonObject>());
	const TSharedRef<FJsonObject> Envelope = MakeShared<FJsonObject>();
	Envelope->SetBoolField(TEXT("ok"), false);
	Envelope->SetObjectField(TEXT("error"), Body);
	return Envelope;
}

FServer::FFail FServer::Failure(int32 Status, const FString& Kind, const FString& Message, bool bRetryable)
{
	FFail Fail;
	Fail.Status = Status;
	Fail.Kind = Kind;
	Fail.Message = Message;
	Fail.bRetryable = bRetryable;
	return Fail;
}

FServer::FFail FServer::NeedsLease(const FString& Message)
{
	FFail Fail = Failure(409, TEXT("conflict"), Message);
	Fail.Data = MakeShared<FJsonObject>();
	Fail.Data->SetBoolField(TEXT("needsLease"), true);
	return Fail;
}
}

#endif
