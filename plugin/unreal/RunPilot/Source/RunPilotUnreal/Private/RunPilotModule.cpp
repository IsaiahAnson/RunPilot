#include "Modules/ModuleManager.h"

#if RUNPILOT_ENABLED
#include "Misc/CoreDelegates.h"
#include "RunPilotServer.h"
#include "RunPilotSession.h"
#include "UObject/UObjectGlobals.h"
#endif

/**
 * Loads before the game's own module (PostConfigInit). Without -RunPilotSession= on the command line it does nothing
 * at all. With it, the session is checked and the run claimed before any game code runs, and the API starts once the
 * engine is up.
 */
class FRunPilotUnrealModule final : public IModuleInterface
{
public:
	virtual void StartupModule() override
	{
#if RUNPILOT_ENABLED
		if (!RunPilot::Claim())
		{
			return;
		}
		Server = MakeUnique<RunPilot::FServer>();
		FCoreDelegates::GetOnPostEngineInit().AddRaw(this, &FRunPilotUnrealModule::EngineUp);
		FCoreUObjectDelegates::PostLoadMapWithWorld.AddRaw(this, &FRunPilotUnrealModule::MapLoaded);
		FCoreDelegates::OnEnginePreExit.AddRaw(this, &FRunPilotUnrealModule::GameExiting);
#endif
	}

	virtual void ShutdownModule() override
	{
#if RUNPILOT_ENABLED
		FCoreDelegates::GetOnPostEngineInit().RemoveAll(this);
		FCoreUObjectDelegates::PostLoadMapWithWorld.RemoveAll(this);
		FCoreDelegates::OnEnginePreExit.RemoveAll(this);
		Server.Reset();
#endif
	}

#if RUNPILOT_ENABLED
private:
	void EngineUp() { Server->Start(); }
	void MapLoaded(UWorld* World) { Server->MapLoaded(World); }
	void GameExiting() { Server->GameExiting(); }

	TUniquePtr<RunPilot::FServer> Server;
#endif
};

IMPLEMENT_MODULE(FRunPilotUnrealModule, RunPilotUnreal)
