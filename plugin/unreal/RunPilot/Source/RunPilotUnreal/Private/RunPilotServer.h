// The game's side of the RunPilot protocol: a token-checked HTTP API on 127.0.0.1, run on the game thread.
#pragma once

#include "CoreMinimal.h"

#if RUNPILOT_ENABLED

#include "Containers/Ticker.h"
#include "Dom/JsonObject.h"
#include "HttpResultCallback.h"
#include "HttpServerRequest.h"
#include "InputCoreTypes.h"

class IHttpRouter;
class UWorld;
class UObject;
struct FHttpServerResponse;

namespace RunPilot
{
	class FLogCapture;

	class FServer
	{
	public:
		FServer();
		~FServer();

		/** After the engine is up: starts the listener, the log capture and the ticker, then writes hello.json. */
		void Start();
		void MapLoaded(UWorld* World);
		void GameExiting();

	private:
		/** A refused request or a failed command: the HTTP status and the protocol's error kind. */
		struct FFail
		{
			int32 Status = 500;
			FString Kind;
			FString Message;
			bool bRetryable = false;
			TSharedPtr<FJsonObject> Data;
		};
		using FResult = TSharedPtr<FJsonObject>;
		using FRun = TFunction<FResult(const TSharedPtr<FJsonObject>& Args, TOptional<FFail>& Fail)>;

		struct FCommand
		{
			FString Name;
			FString Summary;
			bool bMutates = false;
			TArray<TPair<FString, FString>> Args;    // name, "type" or "type?" for optional
			FRun Run;
		};

		struct FHeld
		{
			FKey Key;
			double ReleaseAt = 0.0;                    // 0: held until released
		};

		struct FWait
		{
			FHttpResultCallback Done;
			int64 After = 0;
			double Until = 0.0;
			TArray<FString> Kinds;
			int32 Limit = 500;
		};

		using FOnFrame = TFunction<FResult(const TArray<FColor>& Pixels, int32 Width, int32 Height, TOptional<FFail>& Fail)>;

		/** A call that goes on after its answer: a held key until its release, or a capture until the next frame. */
		struct FRunning
		{
			FString Id;
			double Began = 0.0;
			double Deadline = 0.0;                   // the call's timeoutMs: then it ends "timeout"
			double EndsAt = 0.0;                     // a timed job ends here with Result; 0 for one that waits on a frame
			FResult Result;
			FOnFrame OnFrame;                        // set: the job ends with what this makes of the next frame
			FKey ReleaseKey;                         // a held key let go when the job ends, however it ends
			bool bEndsWithLease = false;             // input: the lease it was called under ending cancels it
		};

		/** Someone waiting on a job: the call itself (202 after waitMs) or GET /v1/jobs/{id} (200 after waitMs). */
		struct FJobWait
		{
			FString Id;
			FHttpResultCallback Done;
			double Until = 0.0;
			};

		/** GET /v1/capture waiting for the next frame. */
		struct FShotWait
		{
			FHttpResultCallback Done;
			int32 MaxWidth = 960;
			int32 Quality = 80;
			double Began = 0.0;
		};

		bool Tick(float DeltaTime);
		bool Handle(const FHttpServerRequest& Request, const FHttpResultCallback& Done);

		TSharedRef<FJsonObject> Hello() const;
		TSharedRef<FJsonObject> Health() const;
		TSharedRef<FJsonObject> CommandList() const;
		TSharedRef<FJsonObject> LeaseResult(double ExpiresInMs) const;
		void WriteHello() const;
		void Call(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done);
		void Lease(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done);
		void Quit(const TSharedPtr<FJsonObject>& Body, const FHttpResultCallback& Done);
		void Events(const TMap<FString, FString>& Query, const FHttpResultCallback& Done);
		TSharedRef<FJsonObject> EventsSince(int64 After, const TArray<FString>& Kinds, int32 Limit) const;
		void Logs(const TMap<FString, FString>& Query, const FHttpResultCallback& Done) const;
		void Capture(const TMap<FString, FString>& Query, const FHttpResultCallback& Done);

		void StoreJob(const FString& Id, const TSharedRef<FJsonObject>& Envelope, int32 Status = 200);
		void FinishJob(int32 Index, const FResult& Result, const TOptional<FFail>& Fail, const TCHAR* State);
		void TickJobs(double Now);
		void AnswerJobWaits(const FString& Id, int32 Status, const TSharedRef<FJsonObject>& Envelope);
		void CancelJobs(bool bInputOnly, const TCHAR* State, const FFail& Why);
		void AskFrame(bool bShowUI);
		void StopAskingFrame();
		void FrameTaken(int32 Width, int32 Height, const TArray<FColor>& Pixels);
		void HdrFrameTaken(int32 Width, int32 Height, const TArray<FLinearColor>& Pixels);

		void Register(const FString& Name, const FString& Summary, bool bMutates, TArray<TPair<FString, FString>> ArgSpec, FRun Run);
		void RegisterCommands();
		bool LeaseLive() const;
		void EndLease();
		void ReleaseInput();
		void Emit(const FString& Kind, const TSharedRef<FJsonObject>& Data);
		void DrainLogs();
		void WatchState();
		void AnswerWaits(bool bAll);

		static bool Encode(TArray<FColor> Pixels, int32 Width, int32 Height, int32 MaxWidth, int32 Quality, TArray<uint8>& Jpeg,
			int32& OutWidth, int32& OutHeight, double& Brightness);
		UWorld* GameWorld() const;

		static TUniquePtr<FHttpServerResponse> Respond(int32 Status, const TSharedRef<FJsonObject>& Envelope);
		static TSharedRef<FJsonObject> Ok(const TSharedPtr<FJsonObject>& Result);
		static TSharedRef<FJsonObject> Error(const FFail& Fail);
		static FFail Failure(int32 Status, const FString& Kind, const FString& Message, bool bRetryable = false);
		static FFail NeedsLease(const FString& Message);

		TSharedPtr<IHttpRouter> Router;
		FDelegateHandle Preprocessor;
		FTSTicker::FDelegateHandle TickHandle;
		TUniquePtr<FLogCapture> LogCapture;

		int32 Port = 0;
		double StartedAt = 0.0;
		bool bWorldLoaded = false;
		int32 FramesSinceLoad = 0;
		bool bReady = false;
		bool bFocusReturned = false;
		FString Scene;
		double QuitAt = 0.0;
		bool bTimeScaled = false;

		FString LeaseId;
		FString LeaseOwner;
		double LeaseUntil = 0.0;
		double LastLeaseEnd = 0.0;
		int32 LeaseCount = 0;

		TArray<TSharedPtr<FJsonObject>> EventRing;
		int64 EventSeq = 0;
		FString EventLines;
		TArray<TSharedPtr<FJsonObject>> LogRing;
		int64 LogSeq = 0;
		FString LogLines;
		TMap<uint32, int32> SigCounts;
		TArray<FWait> Waits;

		TMap<FString, TSharedPtr<FJsonObject>> Jobs;
		TArray<FString> JobOrder;
		int32 JobCount = 0;
		TMap<FString, TPair<FString, FString>> RequestIds;    // requestId -> (command, job id)
		TArray<FString> RequestOrder;
		TMap<FString, int32> JobCodes;                          // job id -> the HTTP status it ended with
		TArray<FRunning> Running;
		TArray<FJobWait> JobWaits;
		TOptional<FRunning> Deferred;                           // set by a command's Run: its call becomes a running job

		TArray<FShotWait> ShotWaits;
		FDelegateHandle ShotHandle;
		FDelegateHandle HdrShotHandle;
		double FrameAskedAt = 0.0;                              // 0: no frame asked for

		TArray<FHeld> Held;
		TMap<FString, FCommand> Commands;
		TArray<FString> CommandOrder;
		TMap<FString, FString> Watched;
		double NextWatch = 0.0;
	};
}

#endif
