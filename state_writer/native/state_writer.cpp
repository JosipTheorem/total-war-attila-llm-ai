#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>

#include <cctype>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#pragma comment(lib, "bcrypt.lib")

namespace {

constexpr char kExpectedSha256[] =
    "8a40cbcff108e1cba14cc7eb6c7f4dfb054c7745b236d1bfc0fde5c85e2a353d";

constexpr int kLuaTUserdata = 7;
constexpr int kLuaTString = 4;

// Lua C API RVAs in empire.retail.dll (image base 0x10000000).
// lua_Number in Attila is 32-bit float; avoid pushing/reading numbers directly unless typed float.
constexpr uint32_t RVA_lua_gettop = 0x012C67B0;
constexpr uint32_t RVA_lua_type = 0x012C74E0;
constexpr uint32_t RVA_lua_pushboolean = 0x012C6B80;
constexpr uint32_t RVA_lua_pushstring = 0x012C6D20;
constexpr uint32_t RVA_lua_pushcclosure = 0x012C6BA0;
constexpr uint32_t RVA_lua_tolstring = 0x012C7380;
constexpr uint32_t RVA_lua_touserdata = 0x012C74B0;
constexpr uint32_t RVA_lua_createtable = 0x012C64E0;
constexpr uint32_t RVA_lua_setfield = 0x012C70D0;

// Verified campaign engine RVAs & offsets in empire.retail.dll.
constexpr uint32_t RVA_CampaignEnv_SaveGame = 0x007F6340;
constexpr uint32_t RVA_GlobalCampaign = 0x028D52B0;
constexpr uint32_t OFF_Campaign_Env = 0xA54;
constexpr uint32_t OFF_CampaignEnv_World = 0x28;
constexpr wchar_t kCheckpointStem[] = L"AI_TEST_VANILLA_ROMAN100_V2_ENGINE_CHECKPOINT";
constexpr wchar_t kCheckpointRelativePath[] =
    L"\\The Creative Assembly\\Attila\\save_games\\AI_TEST_VANILLA_ROMAN100_V2_ENGINE_CHECKPOINT.save";

constexpr uint32_t RVA_StringHashMap_Find = 0x000CF7C0;
constexpr uint32_t RVA_String_ctor = 0x000DFCD0;
constexpr uint32_t RVA_String_dtor = 0x000E06F0;
constexpr uint32_t RVA_WeakRef_Get = 0x00716EE0;
constexpr uint32_t RVA_CanInitRecruit = 0x00701410;
constexpr uint32_t RVA_EnsureRecruitExt = 0x007237C0;
constexpr uint32_t RVA_Site_Construct = 0x0082CAD0;
constexpr uint32_t RVA_Obj8b_TryRecruit = 0x00855C90;
constexpr uint32_t RVA_Obj8b_BaseTryRecruit = 0x00855CC0;
constexpr uint32_t RVA_PoolVector_dtor = 0x006DB050;
constexpr uint32_t RVA_LookupFactionProvince = 0x00B8F4F0;
constexpr uint32_t RVA_LookupFactionProvinceNaval = 0x00B8F5C0;
constexpr uint32_t RVA_DB_GetContainer = 0x009D09F0;
constexpr uint32_t RVA_DB_BuildingLevels = 0x00E1B690;
constexpr uint32_t RVA_DB_MainUnits = 0x00E33D00;

// Verified diplomacy engine RVAs & offsets in empire.retail.dll (from TWASE + binary analysis).
constexpr uint32_t RVA_MakeNegotiation = 0x007A71D0;
constexpr uint32_t RVA_DealTerms_ctor = 0x00BFC030;
constexpr uint32_t RVA_DealTerms_dtor = 0x006DB220;
constexpr uint32_t RVA_DealTerms_SetPositiveGold = 0x00C27E70;
constexpr uint32_t RVA_DealTerms_SetNegativeGold = 0x00C58BC0;
constexpr uint32_t RVA_Action_ApplyTerms = 0x00C68550;
constexpr uint32_t RVA_DispatchNeg = 0x00917710;
constexpr uint32_t RVA_NegClose = 0x007B9AA0;
constexpr uint32_t RVA_Neg_Accept = 0x008F07F0;
constexpr uint32_t RVA_Neg_Reject = 0x008FB720;
constexpr uint32_t RVA_CAI_RespondToNeg = 0x00D2A750;
constexpr uint32_t RVA_NegotiateAllowed = 0x00C1AA00;
constexpr uint32_t RVA_TradeMgr_CanEstablishRoute = 0x008346D0;
constexpr uint32_t OFF_World_TradeMgr = 0x1C58;

// Verified siege & pre-battle RVAs in empire.retail.dll.
constexpr uint32_t RVA_CampaignFree = 0x000E98C0;
constexpr uint32_t RVA_SiegeEquip_GetAvailable = 0x00700170;
constexpr uint32_t RVA_Siege_CanAssault = 0x00701350;
constexpr uint32_t RVA_SiegeEquip_AddItem = 0x00703DC0;
constexpr uint32_t RVA_World_InitiateSiegeAssault = 0x007E79F0;
constexpr uint32_t RVA_PreBattle_MaintainSiege = 0x00BB1A30;
constexpr uint32_t RVA_DB_DeployableSiegeItems = 0x00E19B50;

// Verified undefended settlement attack & faction finance RVAs in empire.retail.dll.
constexpr uint32_t RVA_MakeCharHandle = 0x006D1600;
constexpr uint32_t RVA_Faction_MarkCommanded = 0x00716690;
constexpr uint32_t RVA_MoveOrderMgr_AttackGarrison = 0x00A42350;
constexpr uint32_t RVA_Econ_GetCurrent = 0x0083FC90;
constexpr uint32_t RVA_Econ_RecurringExpense = 0x0085D7F0;
constexpr uint32_t RVA_Econ_RecurringIncome = 0x0085D840;
constexpr uint32_t OFF_World_MoveOrderMgr = 0x1C30;
constexpr uint32_t OFF_Char_FactionRef = 0x1C8;
constexpr uint32_t OFF_Faction_Economics = 0x168;
constexpr uint32_t OFF_Site_Vtbl_GetBuildable = 0x78;
// CCQ_REGION_BUILDING_CANCEL_CONSTRUCTION (0x00AE36B0) calls site->vtable[0x10](refund); the UI passes 1.
constexpr uint32_t OFF_Site_Vtbl_Cancel = 0x10;
constexpr uint32_t RVA_VT_RegionSite = 0x01B9A800;  // hordes use 0x01B9D148
constexpr uint32_t RVA_VT_ProjectConstruct = 0x01B9A890;       // on a slot that has a building
constexpr uint32_t RVA_VT_ProjectConstructEmpty = 0x01B9A938;  // on an empty slot
constexpr uint32_t RVA_VT_ProjectDismantle = 0x01B9A900;
constexpr uint32_t OFF_Project_TargetLevel = 0x24;             // building_level record, construct projects only
constexpr uint32_t SIZE_BuildableEntry = 0x28;
constexpr uint32_t OFF_BuildableEntry_Cost = 0x08;

// Verified force management / army reorganization RVAs in empire.retail.dll.
constexpr uint32_t RVA_DisbandUnits = 0x00708B70;
constexpr uint32_t RVA_CanDisband = 0x007014D0;
constexpr uint32_t RVA_MergeUnits = 0x0071D760;
constexpr uint32_t RVA_CheckTransfer = 0x00701780;
constexpr uint32_t RVA_FinaliseExchImpl = 0x0071BB40;
constexpr uint32_t RVA_ForceCanExch = 0x00701760;
constexpr uint32_t RVA_ForceCanExchangeWith = 0x00701210;
constexpr uint32_t RVA_ForceDistExch = 0x00701170;
constexpr uint32_t RVA_CanTransferUnit = 0x007040A0;
constexpr uint32_t RVA_ForceCap = 0x0071F140;
constexpr uint32_t RVA_ForceCount = 0x0071F0E0;
constexpr uint32_t RVA_RecruitArmy = 0x0072BAD0;
constexpr uint32_t RVA_GetLandCandidates = 0x007A65B0;
constexpr uint32_t RVA_GetLandCandidatesRegion = 0x007A6040;
constexpr uint32_t RVA_CandVecDtor = 0x0077D230;
constexpr uint32_t RVA_CopyCand = 0x0075F550;
constexpr uint32_t RVA_RecruitCmdCore = 0x007EED20;
constexpr uint32_t RVA_GetBodyguardUnit = 0x00725470;
constexpr uint32_t RVA_BodyguardCost = 0x00779540;
constexpr uint32_t RVA_DeductTreasury = 0x00841B00;
constexpr uint32_t RVA_SimpleVecVtbl = 0x01AFB0E0;

constexpr uint32_t RVA_Obj8b_VtableForce = 0x01B6F3A4;
constexpr uint32_t RVA_Obj8b_VtableBase = 0x01B6F20C;
constexpr uint32_t RVA_Obj8b_VtableSettledLand = 0x01B6F29C;
constexpr uint32_t RVA_Obj8b_VtableSettledNaval = 0x01B6F32C;

constexpr uint32_t OFF_World_Database = 0x10F0;
constexpr uint32_t OFF_World_Pathfinder = 0x10F8;
constexpr uint32_t OFF_World_CampaignMapHolder = 0x1C28;
constexpr uint32_t OFF_World_PreBattleMgr = 0x1C38;
constexpr uint32_t OFF_World_Negotiation = 0x1C64;
constexpr uint32_t OFF_Pathfinder_Width = 0x6C;
constexpr uint32_t OFF_Pathfinder_Height = 0x70;
constexpr uint32_t OFF_Pathfinder_Tiles = 0xAC;
constexpr uint32_t OFF_CampaignMap_RegionsCount = 0x08;
constexpr uint32_t OFF_CampaignMap_RegionsPtrs = 0x0C;
constexpr uint32_t OFF_CampaignMap_TheatresCount = 0x28;
constexpr uint32_t OFF_CampaignMap_TheatresPtrs = 0x2C;
constexpr uint32_t OFF_CampaignMap_GroundTypesCount = 0x58;
constexpr uint32_t OFF_CampaignMap_GroundTypesPtrs = 0x5C;
constexpr uint32_t OFF_Theatre_GridWidth = 0x48;
constexpr uint32_t OFF_Theatre_GridHeight = 0x4C;
constexpr uint32_t OFF_Theatre_GridTiles = 0x88;  // theatre + 0x48 + 0x40
constexpr uint32_t OFF_CampaignRegion_AreaCount = 0x30;
constexpr uint32_t OFF_CampaignRegion_AreaPtrs = 0x34;
constexpr uint32_t OFF_GroundType_CgtEnum = 0x0C;
constexpr uint32_t OFF_PreBattle_State = 0x38;
constexpr uint32_t OFF_Faction_Record = 0x800;
constexpr uint32_t OFF_Faction_TreatyMgr = 0x824;
constexpr uint32_t OFF_Faction_IsHuman = 0x84C;
constexpr uint32_t OFF_Faction_Overlord = 0x8B4;
constexpr uint32_t OFF_TreatyEntry_Trade = 0x08;
constexpr uint32_t OFF_TreatyEntry_NAP = 0x0B;
constexpr uint32_t OFF_TreatyEntry_RelObj = 0x10;
constexpr uint32_t OFF_TreatyEntry_MilAccess = 0x6C;
constexpr uint32_t OFF_TreatyRel_State = 0x10;
constexpr uint32_t OFF_Neg_FactionA = 0x10;
constexpr uint32_t OFF_Neg_FactionB = 0x14;
constexpr uint32_t OFF_Neg_Outcome = 0x20;
constexpr uint32_t OFF_Neg_ActionCount = 0x510;
constexpr uint32_t OFF_Neg_Actions = 0x514;
constexpr uint32_t OFF_Neg_Proposer = 0x524;
constexpr uint32_t OFF_DipAction_Side = 0x08;
constexpr uint32_t OFF_DipAction_Type = 0x0C;
constexpr uint32_t OFF_DipAction_Available = 0x10;
constexpr uint32_t OFF_DipAction_Blocked = 0x11;
constexpr uint32_t OFF_DipAction_Vtbl_InDeal = 0x28;
constexpr uint32_t RVA_PaymentAction_Vtable = 0x01B97BA0;
constexpr uint32_t RVA_StateGiftAction_Vtable = 0x01B97B50;  // same gold/mode layout as payments
constexpr uint32_t OFF_PaymentAction_Negotiation = 0x04;
constexpr uint32_t OFF_PaymentAction_SignedGold = 0x14;
constexpr uint32_t OFF_PaymentAction_Mode = 0x18;
constexpr int32_t kDipActionPayments = 9;
constexpr int32_t kDipActionStateGift = 8;
constexpr int32_t kDipActionMilitaryAccess = 21;
constexpr int32_t kDipActionMakeTributary = 25;
// Deal terms these two actions need; without them the engine accepts the action but leaves the deal empty.
constexpr uint32_t OFF_DealTerms_AccessTurnsOneWay = 0xC4;    // -1 = no time limit, as in the game's own deals
constexpr uint32_t OFF_DealTerms_AccessTurnsOtherWay = 0xC8;
constexpr uint32_t OFF_DealTerms_BTributaryOfA = 0xCC;
constexpr uint32_t OFF_DealTerms_ATributaryOfB = 0xCD;
constexpr int32_t kLumpSumPayment = 1;
constexpr uint32_t OFF_DBTable_Count = 0x08;
constexpr uint32_t OFF_DBTable_Records = 0x0C;
constexpr uint32_t OFF_DBTable_Index = 0x10;
constexpr uint32_t OFF_Slot_Site = 0x1CC;
constexpr uint32_t OFF_Site_Project = 0x08;
constexpr uint32_t OFF_Site_Building = 0x10;
constexpr uint32_t OFF_Char_ForceRef = 0x1D0;
constexpr uint32_t OFF_Char_RegionRef = 0x5C8;
constexpr uint32_t OFF_Force_FactionRef = 0xB8;
constexpr uint32_t OFF_Force_Siege = 0x344;
constexpr uint32_t OFF_Force_IsNavy = 0x3C0;
constexpr uint32_t OFF_Force_RecruitExt = 0x3EC;
constexpr uint32_t OFF_Gar_SiegeRef = 0x5C;
constexpr uint32_t OFF_Siege_Force = 0x5C;
constexpr uint32_t OFF_Siege_GarRef = 0x60;
constexpr uint32_t OFF_Siege_EquipMgr = 0x68;
constexpr uint32_t OFF_Siege_AttritionThresh = 0x6C;
constexpr uint32_t OFF_Siege_TurnsBesieged = 0x74;
constexpr uint32_t OFF_Siege_SurrenderThresh = 0x78;
constexpr uint32_t OFF_EquipMgr_QueuedCount = 0x2C;
constexpr uint32_t OFF_EquipMgr_QueuedItems = 0x30;
constexpr uint32_t OFF_EquipMgr_CompletedCount = 0x38;
constexpr uint32_t OFF_EquipMgr_CompletedItems = 0x3C;
constexpr uint32_t OFF_EquipMgr_BuildPoints = 0x44;
constexpr uint32_t OFF_SiegeItem_DbRec = 0x10;
constexpr uint32_t OFF_SiegeItem_Progress = 0x14;
constexpr uint32_t OFF_SiegeItem_Completed = 0x18;
constexpr uint32_t OFF_DeployableItem_Cost = 0x20;
constexpr uint32_t OFF_Region_ProvinceRef = 0x350;
constexpr uint32_t OFF_FactionProvince_Obj8b = 0x94;
constexpr uint32_t OFF_FactionProvinceNaval_Obj8b = 0x5C;
constexpr uint32_t OFF_RecruitExt_Obj8b = 0x04;
constexpr uint32_t OFF_Obj8b_Faction = 0x40;
constexpr uint32_t OFF_Obj8b_Force = 0x44;
constexpr uint32_t OFF_Obj8b_Vtbl_PopulatePool = 0x28;
constexpr uint32_t OFF_Obj8b_Vtbl_TryRecruit = 0x3C;
constexpr uint32_t OFF_PoolEntry_Cost = 0x00;
constexpr uint32_t OFF_PoolEntry_Flags = 0x18;
constexpr uint32_t OFF_PoolEntry_MainUnit = 0x1C;
constexpr uint32_t SIZE_PoolEntry = 0x30;

constexpr uint32_t OFF_Entity_Cqi = 0x04;
constexpr uint32_t OFF_Faction_TreasuryMgr = 0x168;
constexpr uint32_t OFF_Treasury_Amount = 0x674;
constexpr uint32_t OFF_Faction_ForceVec = 0x8DC;
constexpr uint32_t OFF_Faction_CharCreator = 0xEE0;
constexpr uint32_t OFF_Settlement_Region = 0x12C;
constexpr uint32_t OFF_Region_CandArg = 0x94;
constexpr uint32_t OFF_Force_UnitCount = 0x364;
constexpr uint32_t OFF_Unit_ForceRef = 0x34;
constexpr uint32_t OFF_Unit_DbRec = 0x40;
constexpr uint32_t OFF_Unit_Men = 0x44;
constexpr uint32_t OFF_Unit_MaxMen = 0x48;
constexpr uint32_t SIZE_CandEntry = 0x48;
constexpr uint32_t OFF_CandEntry_Char = 0x00;
constexpr uint32_t OFF_CandEntry_Cost = 0x0C;
constexpr uint32_t OFF_CandEntry_Flags = 0x18;

struct lua_State;

using lua_CFunction = int(__cdecl*)(lua_State*);
using fn_lua_gettop = int(__cdecl*)(lua_State*);
using fn_lua_type = int(__cdecl*)(lua_State*, int);
using fn_lua_pushboolean = void(__cdecl*)(lua_State*, int);
using fn_lua_pushstring = void(__cdecl*)(lua_State*, const char*);
using fn_lua_pushcclosure = void(__cdecl*)(lua_State*, lua_CFunction, int);
using fn_lua_tolstring = const char*(__cdecl*)(lua_State*, int, size_t*);
using fn_lua_touserdata = void*(__cdecl*)(lua_State*, int);
using fn_lua_createtable = void(__cdecl*)(lua_State*, int, int);
using fn_lua_setfield = void(__cdecl*)(lua_State*, int, const char*);

struct TwTempString {
    uint32_t words[4];
};

struct TwIntVector {
    uint32_t capacity;
    uint32_t count;
    int32_t* data;
};

struct TwPoolVector {
    uint32_t capacity;
    uint32_t count;
    uint8_t* data;
};

using fn_String_ctor = void(__thiscall*)(TwTempString*, const char*);
using fn_String_dtor = void(__thiscall*)(TwTempString*);
using fn_StringHashMap_Find = int32_t*(__thiscall*)(void*, const TwTempString*);
using fn_WeakRef_Get = void*(__thiscall*)(void*);
using fn_CanInitRecruit = bool(__thiscall*)(void*);
using fn_EnsureRecruitExt = void(__thiscall*)(void*);
using fn_Site_Construct = void(__thiscall*)(void*, void*);
using fn_Site_GetBuildable = void(__thiscall*)(void*, TwPoolVector*, uint32_t, uint32_t, uint32_t, uint32_t);
using fn_Obj8b_TryRecruit = void*(__thiscall*)(void*, void*, void*);

struct TwCharHandle {
    void* primary;
    void* secondary;
};
using fn_MakeCharHandle = TwCharHandle*(__thiscall*)(TwCharHandle*, void*);
using fn_Faction_MarkCommanded = void(__thiscall*)(void*);
using fn_MoveOrderMgr_AttackGarrison = bool(__thiscall*)(
    void*, TwCharHandle*, void*, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t, uint32_t);
using fn_Econ_GetCurrent = void*(__thiscall*)(void*);
using fn_Econ_GetInt = int32_t(__thiscall*)(void*);
using fn_Obj8b_PopulatePool = TwPoolVector*(__thiscall*)(void*, TwPoolVector*, void*);
using fn_PoolVector_dtor = void(__thiscall*)(TwPoolVector*);
using fn_LookupFactionProvince = void*(__thiscall*)(void*, void*);
using fn_DB_GetContainer = void*(__thiscall*)(void*);
using fn_DB_TableAccessor = void*(__thiscall*)(void*);

using fn_MakeNegotiation = void*(__thiscall*)(void*, void*, void*, int32_t);
using fn_DealTerms_ctor = void(__thiscall*)(void*);
using fn_DealTerms_dtor = void(__thiscall*)(void*);
using fn_DealTerms_SetGold = void(__thiscall*)(void*, int32_t);
using fn_Action_ApplyTerms = void(__thiscall*)(void*, void*);
using fn_DispatchNeg = void(__thiscall*)(void*, int32_t);
using fn_NegClose = void(__thiscall*)(void*);
using fn_Neg_Accept = void(__thiscall*)(void*);
using fn_Neg_Reject = void(__thiscall*)(void*, int32_t);
using fn_CAI_RespondToNeg = void(__thiscall*)(void*, void*, int32_t);
using fn_DipAction_InDeal = bool(__thiscall*)(void*);
using fn_NegotiateAllowed = bool(__cdecl*)(void*, void*);
using fn_TradeMgr_CanEstablishRoute = int32_t(__thiscall*)(void*, void*, void*);

using fn_CampaignFree = void(__cdecl*)(void*);
using fn_Siege_CanAssault = bool(__thiscall*)(void*);
using fn_SiegeEquip_GetAvailable = TwPoolVector*(__thiscall*)(void*, TwPoolVector*);
using fn_SiegeEquip_AddItem = bool(__thiscall*)(void*, void*);
using fn_PreBattle_MaintainSiege = void(__thiscall*)(void*, void*);
using fn_World_InitiateSiegeAssault = void(__thiscall*)(void*, void*, void*, uint32_t);

struct TwPtrVector {
    uint32_t capacity;
    uint32_t count;
    void** data;
};

struct TwVtblPtrVector {
    uintptr_t vtbl;
    uint32_t capacity;
    uint32_t count;
    void** data;
};

struct TwExchangeData {
    TwVtblPtrVector chars_a_to_b;
    TwVtblPtrVector units_a_to_b;
    TwVtblPtrVector agents_a_to_b;
    TwVtblPtrVector chars_b_to_a;
    TwVtblPtrVector units_b_to_a;
    TwVtblPtrVector agents_b_to_a;
};

struct TwCandVec {
    uint32_t hdr;
    uint32_t cap;
    uint32_t count;
    uint8_t* data;
    uint32_t w4;
    uint32_t w5;
    void* extra_buf;
    uint32_t pad[3];
};

struct TwCandValue {
    uint8_t bytes[0x48];
};

struct TwBodyguardCost {
    uint8_t bytes[0x20];
};

using fn_DisbandUnits = void(__cdecl*)(TwPtrVector*, void*);
using fn_CanDisband = bool(__thiscall*)(void*);
using fn_MergeUnits = void(__cdecl*)(TwPtrVector*);
using fn_FinaliseExchImpl = void(__cdecl*)(void**, void**, TwExchangeData*);
using fn_ForceCanExch = bool(__thiscall*)(void*, void*);
using fn_ForceCanExchangeWith = bool(__thiscall*)(void*, TwVtblPtrVector*, TwVtblPtrVector*);
using fn_ForceDistExch = bool(__thiscall*)(void*, TwVtblPtrVector*, TwVtblPtrVector*);
using fn_CanTransferUnit = bool(__thiscall*)(void*, void*);
using fn_ForceCap = uint32_t(__thiscall*)(void*, uint8_t, int32_t);
using fn_ForceCount = uint32_t(__thiscall*)(void*, uint8_t);
using fn_GetLandCandidates = TwCandVec*(__thiscall*)(void*, TwCandVec*, void*, uint32_t);
using fn_CandVecDtor = void(__thiscall*)(TwCandVec*);
using fn_CopyCand = void*(__thiscall*)(void*, const void*);
using fn_RecruitArmy = void*(__thiscall*)(void*, const TwTempString*, int32_t, const void*, void*, const TwBodyguardCost*);
using fn_RecruitCmdCore = void*(__thiscall*)(void*, TwCandValue, void*, TwBodyguardCost*);
using fn_GetBodyguardUnit = TwPtrVector*(__thiscall*)(void*, TwPtrVector*, uint32_t);
using fn_BodyguardCost = TwBodyguardCost*(__thiscall*)(TwBodyguardCost*, void*, void*);
using fn_DeductTreasury = void(__thiscall*)(void*, int32_t, uint32_t);

struct LuaApi {
    fn_lua_gettop gettop;
    fn_lua_type type;
    fn_lua_pushboolean pushboolean;
    fn_lua_pushstring pushstring;
    fn_lua_pushcclosure pushcclosure;
    fn_lua_tolstring tolstring;
    fn_lua_touserdata touserdata;
    fn_lua_createtable createtable;
    fn_lua_setfield setfield;
};

struct EngineGuardState {
    bool initialized;
    bool ok;
    uintptr_t base;
    uint32_t image_size;
    char status[256];
    char sha256_hex[65];
    LuaApi lua;
};

EngineGuardState g_state = {};

inline bool IsCanonicalPtr(const void* p) {
    const uintptr_t addr = reinterpret_cast<uintptr_t>(p);
    // Attila.exe is PE /LARGEADDRESSAWARE, so WOW64 user-mode allocations span up to 0xFFFEFFFF.
    return addr >= 0x10000u && addr < 0xFFFF0000u;
}

inline bool IsAlignedPtr(const void* p) {
    return IsCanonicalPtr(p) && ((reinterpret_cast<uintptr_t>(p) & 0x3u) == 0);
}

bool Utf8OrAcpToWide(const char* src, wchar_t* dst, size_t dst_cap) {
    if (!src || !dst || dst_cap == 0) return false;
    dst[0] = L'\0';
    if (!src[0]) return true;
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, src, -1, dst, static_cast<int>(dst_cap));
    if (n > 0) return true;
    n = MultiByteToWideChar(CP_ACP, 0, src, -1, dst, static_cast<int>(dst_cap));
    return n > 0;
}

bool MoveFileReplaceWithRetryW(const wchar_t* tmp_path, const wchar_t* dst_path, DWORD flags) {
    for (int attempt = 0; attempt < 12; ++attempt) {
        if (MoveFileExW(tmp_path, dst_path, flags)) {
            return true;
        }
        const DWORD err = GetLastError();
        if (err != ERROR_SHARING_VIOLATION && err != ERROR_ACCESS_DENIED && err != ERROR_LOCK_VIOLATION) {
            return false;
        }
        Sleep(5);
    }
    return false;
}

bool ComputeFileSha256W(const wchar_t* path, char* hex_out, char* err_out, size_t err_cap) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        std::snprintf(err_out, err_cap, "CreateFileW failed (%lu)", GetLastError());
        return false;
    }

    BCRYPT_ALG_HANDLE alg = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    DWORD hash_len = 0;
    DWORD obj_len = 0;
    DWORD res_len = 0;
    uint8_t* hash_obj = nullptr;
    bool ok = false;

    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) != 0) {
        std::snprintf(err_out, err_cap, "BCryptOpenAlgorithmProvider failed");
    } else if (BCryptGetProperty(alg, BCRYPT_OBJECT_LENGTH, reinterpret_cast<PUCHAR>(&obj_len), sizeof(obj_len), &res_len, 0) != 0 ||
               BCryptGetProperty(alg, BCRYPT_HASH_LENGTH, reinterpret_cast<PUCHAR>(&hash_len), sizeof(hash_len), &res_len, 0) != 0 ||
               hash_len != 32) {
        std::snprintf(err_out, err_cap, "BCryptGetProperty failed");
    } else {
        hash_obj = static_cast<uint8_t*>(HeapAlloc(GetProcessHeap(), 0, obj_len));
        if (!hash_obj) {
            std::snprintf(err_out, err_cap, "HeapAlloc failed");
        } else if (BCryptCreateHash(alg, &hash, hash_obj, obj_len, nullptr, 0, 0) != 0) {
            std::snprintf(err_out, err_cap, "BCryptCreateHash failed");
        } else {
            uint8_t buf[65536];
            DWORD bytes_read = 0;
            bool read_err = false;
            while (ReadFile(file, buf, sizeof(buf), &bytes_read, nullptr)) {
                if (bytes_read == 0) break;
                if (BCryptHashData(hash, buf, bytes_read, 0) != 0) {
                    std::snprintf(err_out, err_cap, "BCryptHashData failed");
                    read_err = true;
                    break;
                }
            }
            if (!read_err) {
                uint8_t digest[32] = {};
                if (BCryptFinishHash(hash, digest, sizeof(digest), 0) != 0) {
                    std::snprintf(err_out, err_cap, "BCryptFinishHash failed");
                } else {
                    for (size_t i = 0; i < 32; ++i) {
                        std::snprintf(hex_out + (i * 2), 3, "%02x", digest[i]);
                    }
                    hex_out[64] = '\0';
                    ok = true;
                }
            }
        }
    }

    if (hash) BCryptDestroyHash(hash);
    if (hash_obj) HeapFree(GetProcessHeap(), 0, hash_obj);
    if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    CloseHandle(file);
    return ok;
}

bool CheckPrologue(uintptr_t base, uint32_t image_size, uint32_t rva,
                   const uint8_t expected[6], const char* name,
                   char* err_out, size_t err_cap) {
    if (rva + 6 > image_size) {
        std::snprintf(err_out, err_cap, "RVA out of image bounds for %s (0x%08X)", name, rva);
        return false;
    }
    const uint8_t* actual = reinterpret_cast<const uint8_t*>(base + rva);
    if (std::memcmp(actual, expected, 6) != 0) {
        std::snprintf(err_out, err_cap,
                      "prologue mismatch at %s (0x%08X): got %02x%02x%02x%02x%02x%02x",
                      name, rva, actual[0], actual[1], actual[2], actual[3], actual[4], actual[5]);
        return false;
    }
    return true;
}

void EnsureInit() {
    if (g_state.initialized) return;
    g_state.initialized = true;
    g_state.ok = false;

    HMODULE mod = GetModuleHandleA("empire.retail.dll");
    if (!mod) {
        std::snprintf(g_state.status, sizeof(g_state.status), "empire.retail.dll not loaded");
        return;
    }

    const uintptr_t base = reinterpret_cast<uintptr_t>(mod);
    g_state.base = base;

    const auto* dos = reinterpret_cast<const IMAGE_DOS_HEADER*>(base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) {
        std::snprintf(g_state.status, sizeof(g_state.status), "invalid DOS signature");
        return;
    }
    const auto* nt = reinterpret_cast<const IMAGE_NT_HEADERS32*>(base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE || nt->FileHeader.Machine != IMAGE_FILE_MACHINE_I386) {
        std::snprintf(g_state.status, sizeof(g_state.status), "invalid x86 PE header");
        return;
    }
    g_state.image_size = nt->OptionalHeader.SizeOfImage;

    // Bind Lua C API regardless so callers always get structured Lua status tables.
    g_state.lua.gettop = reinterpret_cast<fn_lua_gettop>(base + RVA_lua_gettop);
    g_state.lua.type = reinterpret_cast<fn_lua_type>(base + RVA_lua_type);
    g_state.lua.pushboolean = reinterpret_cast<fn_lua_pushboolean>(base + RVA_lua_pushboolean);
    g_state.lua.pushstring = reinterpret_cast<fn_lua_pushstring>(base + RVA_lua_pushstring);
    g_state.lua.pushcclosure = reinterpret_cast<fn_lua_pushcclosure>(base + RVA_lua_pushcclosure);
    g_state.lua.tolstring = reinterpret_cast<fn_lua_tolstring>(base + RVA_lua_tolstring);
    g_state.lua.touserdata = reinterpret_cast<fn_lua_touserdata>(base + RVA_lua_touserdata);
    g_state.lua.createtable = reinterpret_cast<fn_lua_createtable>(base + RVA_lua_createtable);
    g_state.lua.setfield = reinterpret_cast<fn_lua_setfield>(base + RVA_lua_setfield);

    wchar_t mod_path[1024] = {};
    if (!GetModuleFileNameW(mod, mod_path, 1024)) {
        std::snprintf(g_state.status, sizeof(g_state.status), "GetModuleFileNameW failed");
        return;
    }

    char hash_err[128] = {};
    if (!ComputeFileSha256W(mod_path, g_state.sha256_hex, hash_err, sizeof(hash_err))) {
        std::snprintf(g_state.status, sizeof(g_state.status), "SHA-256 check error: %s", hash_err);
        return;
    }
    if (std::strcmp(g_state.sha256_hex, kExpectedSha256) != 0) {
        std::snprintf(g_state.status, sizeof(g_state.status),
                      "engine SHA-256 mismatch: %.16s... != %.16s...",
                      g_state.sha256_hex, kExpectedSha256);
        return;
    }

    struct PrologueSpec {
        uint32_t rva;
        uint8_t bytes[6];
        const char* name;
    };
    static const PrologueSpec kPrologues[] = {
        {RVA_StringHashMap_Find, {0x51, 0x53, 0x55, 0x56, 0x8B, 0xF1}, "StringHashMap_Find"},
        {RVA_String_ctor,        {0x8B, 0x54, 0x24, 0x04, 0x8B, 0xC2}, "String_ctor"},
        {RVA_WeakRef_Get,        {0x8B, 0x41, 0x04, 0x85, 0xC0, 0x74}, "WeakRef_Get"},
        {RVA_CanInitRecruit,     {0x56, 0x8B, 0xF1, 0x8D, 0x8E, 0x7C}, "CanInitRecruit"},
        {RVA_EnsureRecruitExt,   {0x51, 0x56, 0x8B, 0xF1, 0xE8, 0x47}, "EnsureRecruitExt"},
        {RVA_Site_Construct,     {0x64, 0xA1, 0x2C, 0x00, 0x00, 0x00}, "Site_Construct"},
        {RVA_Obj8b_TryRecruit,   {0x56, 0x8B, 0xF1, 0x8B, 0x4E, 0x44}, "Obj8b_TryRecruit"},
        {RVA_Obj8b_BaseTryRecruit, {0x83, 0xEC, 0x30, 0x53, 0x8B, 0xD9}, "Obj8b_BaseTryRecruit"},
        {RVA_PoolVector_dtor,    {0x53, 0x8B, 0x59, 0x08, 0x85, 0xDB}, "PoolVector_dtor"},
        {RVA_LookupFactionProvince, {0x53, 0x56, 0x57, 0x8B, 0xF9, 0x8B}, "LookupFactionProvince"},
        {RVA_LookupFactionProvinceNaval, {0x53, 0x8B, 0xD9, 0x55, 0x56, 0x57}, "LookupFactionProvinceNaval"},
        {RVA_DB_GetContainer,    {0x8B, 0x01, 0x8B, 0x40, 0x30, 0x8B}, "DB_GetContainer"},
        {RVA_DB_BuildingLevels,  {0x81, 0xEC, 0x04, 0x01, 0x00, 0x00}, "DB_BuildingLevels"},
        {RVA_DB_MainUnits,       {0x81, 0xEC, 0xB0, 0x00, 0x00, 0x00}, "DB_MainUnits"},
        {RVA_MakeNegotiation,    {0x56, 0xFF, 0x74, 0x24, 0x10, 0x8B}, "MakeNegotiation"},
        {RVA_DealTerms_ctor,     {0xC7, 0x01, 0x00, 0x00, 0x00, 0x00}, "DealTerms_ctor"},
        {RVA_DealTerms_dtor,     {0x56, 0x8B, 0xF1, 0x8B, 0x86, 0x44}, "DealTerms_dtor"},
        {RVA_DealTerms_SetPositiveGold,  {0x8B, 0x44, 0x24, 0x04, 0x89, 0x41}, "DealTerms_SetPositiveGold"},
        {RVA_DealTerms_SetNegativeGold, {0x8B, 0x44, 0x24, 0x04, 0xF7, 0xD8}, "DealTerms_SetNegativeGold"},
        {RVA_Action_ApplyTerms,       {0x83, 0xEC, 0x0C, 0x53, 0xFF, 0x74}, "Action_ApplyTerms"},
        {RVA_DispatchNeg,             {0x83, 0xEC, 0x54, 0x55, 0x6A, 0x00}, "DispatchNeg"},
        {RVA_NegClose,                {0x51, 0x55, 0x8B, 0xE9, 0x83, 0xBD}, "NegClose"},
        {RVA_Neg_Accept,              {0x81, 0xEC, 0xC4, 0x01, 0x00, 0x00}, "Neg_Accept"},
        {RVA_Neg_Reject,              {0x83, 0xEC, 0x6C, 0x53, 0x55, 0x8B}, "Neg_Reject"},
        {RVA_CAI_RespondToNeg,        {0x53, 0x8B, 0xD9, 0x56, 0x8B, 0x8B}, "CAI_RespondToNeg"},
        {RVA_NegotiateAllowed,        {0x56, 0x8B, 0x74, 0x24, 0x0C, 0x57}, "NegotiateAllowed"},
        {RVA_TradeMgr_CanEstablishRoute, {0x55, 0x8B, 0xEC, 0x83, 0xE4, 0xF8}, "TradeMgr_CanEstablishRoute"},
        {RVA_CampaignFree,            {0x83, 0xEC, 0x08, 0x56, 0x8B, 0x74}, "CampaignFree"},
        {RVA_SiegeEquip_GetAvailable, {0x83, 0xEC, 0x3C, 0x53, 0x8B, 0x5C}, "SiegeEquip_GetAvailable"},
        {RVA_Siege_CanAssault,        {0x56, 0x8B, 0xF1, 0x57, 0x80, 0xBE}, "Siege_CanAssault"},
        {RVA_SiegeEquip_AddItem,      {0x83, 0xEC, 0x0C, 0x53, 0x56, 0x8B}, "SiegeEquip_AddItem"},
        {RVA_World_InitiateSiegeAssault, {0x83, 0xEC, 0x14, 0x53, 0x56, 0x8B}, "World_InitiateSiegeAssault"},
        {RVA_PreBattle_MaintainSiege, {0x56, 0x57, 0x8B, 0xF9, 0x8D, 0x4F}, "PreBattle_MaintainSiege"},
        {RVA_DB_DeployableSiegeItems, {0x83, 0xEC, 0x64, 0x53, 0x57, 0x8B}, "DB_DeployableSiegeItems"},
        {RVA_DisbandUnits,            {0x81, 0xEC, 0x98, 0x00, 0x00, 0x00}, "DisbandUnits"},
        {RVA_CanDisband,              {0x56, 0x57, 0x8B, 0xF1, 0xE8, 0x27}, "CanDisband"},
        {RVA_MergeUnits,              {0x81, 0xEC, 0x9C, 0x00, 0x00, 0x00}, "MergeUnits"},
        {RVA_CheckTransfer,           {0x53, 0x8B, 0x5C, 0x24, 0x08, 0x56}, "CheckTransfer"},
        {RVA_FinaliseExchImpl,        {0x8B, 0x4C, 0x24, 0x04, 0x83, 0xEC}, "FinaliseExchImpl"},
        {RVA_ForceCanExch,            {0x8B, 0x44, 0x24, 0x04, 0x80, 0xB8}, "ForceCanExch"},
        {RVA_ForceCanExchangeWith,    {0x53, 0x55, 0x56, 0x8B, 0x74, 0x24}, "ForceCanExchangeWith"},
        {RVA_ForceDistExch,           {0x80, 0xB9, 0xC0, 0x03, 0x00, 0x00}, "ForceDistExch"},
        {RVA_CanTransferUnit,         {0x56, 0x57, 0x8B, 0x7C, 0x24, 0x0C}, "CanTransferUnit"},
        {RVA_ForceCap,                {0x53, 0x8A, 0x5C, 0x24, 0x08, 0x56}, "ForceCap"},
        {RVA_ForceCount,              {0x53, 0x55, 0x56, 0x8D, 0xA9, 0xDC}, "ForceCount"},
        {RVA_RecruitArmy,             {0x83, 0xEC, 0x0C, 0x55, 0x56, 0x57}, "RecruitArmy"},
        {RVA_GetLandCandidates,       {0xFF, 0x74, 0x24, 0x0C, 0x6A, 0x00}, "GetLandCandidates"},
        {RVA_CandVecDtor,             {0x53, 0x57, 0x8B, 0xF9, 0x8B, 0x47}, "CandVecDtor"},
        {RVA_CopyCand,                {0x56, 0x8B, 0x74, 0x24, 0x08, 0x57}, "CopyCand"},
        {RVA_RecruitCmdCore,          {0x51, 0x53, 0x55, 0x8B, 0x6C, 0x24}, "RecruitCmdCore"},
        {RVA_GetBodyguardUnit,        {0x8B, 0x44, 0x24, 0x08, 0x56, 0x8B}, "GetBodyguardUnit"},
        {RVA_BodyguardCost,           {0x53, 0x56, 0x8B, 0x74, 0x24, 0x10}, "BodyguardCost"},
        {RVA_DeductTreasury,          {0x83, 0xEC, 0x18, 0x56, 0x57, 0x8B}, "DeductTreasury"},
    };
    for (const auto& spec : kPrologues) {
        if (!CheckPrologue(base, g_state.image_size, spec.rva, spec.bytes, spec.name,
                           g_state.status, sizeof(g_state.status))) {
            return;
        }
    }

    // String_dtor starts with `cmp dword ptr [ecx+8], imm32` where imm32 is relocated from 0x11EF967E.
    if (RVA_String_dtor + 7 > g_state.image_size) {
        std::snprintf(g_state.status, sizeof(g_state.status), "RVA out of image bounds for String_dtor");
        return;
    }
    const uint8_t* dtor_code = reinterpret_cast<const uint8_t*>(base + RVA_String_dtor);
    const uint32_t expected_sentinel = static_cast<uint32_t>(base + 0x01EF967Eu);
    uint32_t actual_sentinel = 0;
    std::memcpy(&actual_sentinel, dtor_code + 3, sizeof(actual_sentinel));
    if (dtor_code[0] != 0x81 || dtor_code[1] != 0x79 || dtor_code[2] != 0x08 ||
        actual_sentinel != expected_sentinel) {
        std::snprintf(g_state.status, sizeof(g_state.status),
                      "prologue mismatch at String_dtor (0x%08X): got %02x%02x%02x %08X (expected sentinel %08X)",
                      RVA_String_dtor, dtor_code[0], dtor_code[1], dtor_code[2],
                      actual_sentinel, expected_sentinel);
        return;
    }

    g_state.ok = true;
    std::snprintf(g_state.status, sizeof(g_state.status), "ready");
}

void* DbFindRecord(uintptr_t base, void* table, const char* key) {
    if (!IsAlignedPtr(table) || !key || !key[0]) return nullptr;

    const auto str_ctor = reinterpret_cast<fn_String_ctor>(base + RVA_String_ctor);
    const auto str_dtor = reinterpret_cast<fn_String_dtor>(base + RVA_String_dtor);
    const auto map_find = reinterpret_cast<fn_StringHashMap_Find>(base + RVA_StringHashMap_Find);

    TwTempString tw_key = {};
    str_ctor(&tw_key, key);
    int32_t* idx_ptr = map_find(static_cast<uint8_t*>(table) + OFF_DBTable_Index, &tw_key);
    str_dtor(&tw_key);

    if (!idx_ptr) return nullptr;
    const uint32_t idx = static_cast<uint32_t>(*idx_ptr);
    const uint32_t count = *reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(table) + OFF_DBTable_Count);
    if (idx >= count) return nullptr;

    void** records = *reinterpret_cast<void***>(static_cast<uint8_t*>(table) + OFF_DBTable_Records);
    if (!IsAlignedPtr(records)) return nullptr;
    void* rec = records[idx];
    return IsAlignedPtr(rec) ? rec : nullptr;
}

void* ResolveDbTable(uintptr_t base, void* world, uint32_t table_accessor_rva) {
    if (!IsAlignedPtr(world)) return nullptr;
    const auto get_container = reinterpret_cast<fn_DB_GetContainer>(base + RVA_DB_GetContainer);
    void* db = get_container(static_cast<uint8_t*>(world) + OFF_World_Database);
    if (!IsAlignedPtr(db)) return nullptr;
    const auto get_table = reinterpret_cast<fn_DB_TableAccessor>(base + table_accessor_rva);
    void* table = get_table(db);
    return IsAlignedPtr(table) ? table : nullptr;
}

void* SehUnwrapUdDiag(lua_State* L, int idx, const char* arg_name,
                      char* err_out, size_t err_cap) {
    const int ltype = g_state.lua.type(L, idx);
    if (ltype != kLuaTUserdata) {
        std::snprintf(err_out, err_cap,
                      "arg %d (%s) lua_type=%d (expected userdata)",
                      idx, arg_name, ltype);
        return nullptr;
    }
    void* ud = g_state.lua.touserdata(L, idx);
    if (!IsAlignedPtr(ud)) {
        std::snprintf(err_out, err_cap,
                      "arg %d (%s) invalid ud=0x%08X",
                      idx, arg_name, static_cast<unsigned>(reinterpret_cast<uintptr_t>(ud)));
        return nullptr;
    }
    __try {
        uintptr_t wrapper = *reinterpret_cast<uintptr_t*>(ud);
        if (!IsAlignedPtr(reinterpret_cast<void*>(wrapper))) {
            std::snprintf(err_out, err_cap,
                          "arg %d (%s) invalid wrapper=0x%08X (ud=0x%08X)",
                          idx, arg_name, static_cast<unsigned>(wrapper),
                          static_cast<unsigned>(reinterpret_cast<uintptr_t>(ud)));
            return nullptr;
        }
        uintptr_t inner = *reinterpret_cast<uintptr_t*>(wrapper + 8);
        if (!IsAlignedPtr(reinterpret_cast<void*>(inner))) {
            std::snprintf(err_out, err_cap,
                          "arg %d (%s) invalid inner=0x%08X (wrapper=0x%08X ud=0x%08X)",
                          idx, arg_name, static_cast<unsigned>(inner),
                          static_cast<unsigned>(wrapper),
                          static_cast<unsigned>(reinterpret_cast<uintptr_t>(ud)));
            return nullptr;
        }
        return reinterpret_cast<void*>(inner);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap,
                      "arg %d (%s) SEH 0x%08lX unwrapping ud=0x%08X",
                      idx, arg_name, GetExceptionCode(),
                      static_cast<unsigned>(reinterpret_cast<uintptr_t>(ud)));
        return nullptr;
    }
}

struct SlotProbeInfo {
    bool has_site;
    bool has_building;
    bool is_constructing;
    bool building_key_found;
    bool probed_buildables;
    uintptr_t slot_ptr;
    uintptr_t site_ptr;
    uintptr_t project_ptr;
    uintptr_t building_ptr;
    const char* project_kind;
    char project_key[128];
    char buildable_json[4096];
    char buildable_cost_json[8192];
};

void DumpSlotBuildablesJson(uintptr_t base, void* site, char* out, size_t cap, char* costs, size_t costs_cap) {
    if (!out || cap < 4) return;
    std::snprintf(out, cap, "[]");
    std::snprintf(costs, costs_cap, "{}");
    size_t cpos = 1;
    if (!IsAlignedPtr(site)) return;
    uintptr_t* vtbl = *reinterpret_cast<uintptr_t**>(site);
    if (!IsAlignedPtr(vtbl) || vtbl[OFF_Site_Vtbl_GetBuildable / 4] == 0) return;

    const auto get_buildable =
        reinterpret_cast<fn_Site_GetBuildable>(vtbl[OFF_Site_Vtbl_GetBuildable / 4]);
    const auto free_fn = reinterpret_cast<fn_CampaignFree>(base + RVA_CampaignFree);
    TwPoolVector vec = {};
    get_buildable(site, &vec, 1, 1, 0, 0);

    size_t pos = 0;
    out[pos++] = '[';
    bool first = true;
    const uint32_t max_entries = vec.count > 64 ? 64 : vec.count;
    if (IsCanonicalPtr(vec.data) && max_entries > 0) {
        for (uint32_t i = 0; i < max_entries; ++i) {
            const uint8_t* entry = vec.data + i * SIZE_BuildableEntry;
            void* bld_rec = *reinterpret_cast<void* const*>(entry);
            if (!IsAlignedPtr(bld_rec)) continue;
            const uint32_t klen = *reinterpret_cast<const uint32_t*>(bld_rec);
            const char* kptr = *reinterpret_cast<const char* const*>(
                static_cast<const uint8_t*>(bld_rec) + 8);
            if (!IsCanonicalPtr(kptr) || klen == 0 || klen >= 128) continue;
            char key_buf[128] = {};
            for (uint32_t c = 0; c < klen && c + 1 < sizeof(key_buf); ++c) {
                const char ch_b = kptr[c];
                key_buf[c] = (ch_b == '"' || ch_b == '\\' || ch_b < 0x20) ? '_' : ch_b;
            }
            if (pos + klen + 8 >= cap) break;
            pos += static_cast<size_t>(std::snprintf(
                out + pos, cap - pos, "%s\"%s\"", first ? "" : ",", key_buf));
            // The game's own price for this slot, discounts included (live 26 Dec 2026: equal to the gold charged).
            const int32_t cost = *reinterpret_cast<const int32_t*>(entry + OFF_BuildableEntry_Cost);
            if (cost >= 0 && cost < 1000000 && cpos + klen + 24 < costs_cap) {
                cpos += static_cast<size_t>(std::snprintf(
                    costs + cpos, costs_cap - cpos, "%s\"%s\":%d", cpos == 1 ? "" : ",", key_buf, cost));
            }
            first = false;
        }
    }
    costs[cpos] = '}';
    costs[cpos + 1] = '\0';
    if (pos + 2 <= cap) {
        out[pos++] = ']';
        out[pos] = '\0';
    } else {
        out[cap - 2] = ']';
        out[cap - 1] = '\0';
    }
    if (IsCanonicalPtr(vec.data)) {
        free_fn(vec.data);
    }
}

// What a slot's active project does: "construct" (with the ordered building key), "dismantle" or "other".
const char* ReadProject(uintptr_t base, void* proj, char* key_out, size_t key_cap) {
    key_out[0] = '\0';
    const uintptr_t vt = *reinterpret_cast<uintptr_t*>(proj);
    if (vt == base + RVA_VT_ProjectDismantle) return "dismantle";
    if (vt != base + RVA_VT_ProjectConstruct && vt != base + RVA_VT_ProjectConstructEmpty) return "other";
    void* rec = *reinterpret_cast<void**>(static_cast<uint8_t*>(proj) + OFF_Project_TargetLevel);
    if (!IsAlignedPtr(rec)) return "construct";
    const uint32_t klen = *reinterpret_cast<const uint32_t*>(rec);
    const char* kptr = *reinterpret_cast<const char* const*>(static_cast<const uint8_t*>(rec) + 8);
    if (!IsCanonicalPtr(kptr) || klen == 0 || klen >= key_cap) return "construct";
    std::memcpy(key_out, kptr, klen);
    key_out[klen] = '\0';
    return "construct";
}

int SehProbeSlot(uintptr_t base, void* world, void* slot, const char* building_key,
                 bool want_buildables, SlotProbeInfo* out, char* err_out, size_t err_cap) {
    std::memset(out, 0, sizeof(*out));
    std::snprintf(out->buildable_json, sizeof(out->buildable_json), "[]");
    std::snprintf(out->buildable_cost_json, sizeof(out->buildable_cost_json), "{}");
    out->slot_ptr = reinterpret_cast<uintptr_t>(slot);
    __try {
        void* site = *reinterpret_cast<void**>(static_cast<uint8_t*>(slot) + OFF_Slot_Site);
        if (!IsAlignedPtr(site)) {
            std::snprintf(err_out, err_cap, "slot site pointer is null");
            return 1;
        }
        out->has_site = true;
        out->site_ptr = reinterpret_cast<uintptr_t>(site);
        void* proj = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        void* bld = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Building);
        out->project_ptr = reinterpret_cast<uintptr_t>(proj);
        out->building_ptr = reinterpret_cast<uintptr_t>(bld);
        out->has_building = IsAlignedPtr(bld);
        out->is_constructing = IsAlignedPtr(proj);
        if (out->is_constructing) {
            out->project_kind = ReadProject(base, proj, out->project_key, sizeof(out->project_key));
        }
        if (building_key && building_key[0]) {
            void* tbl = ResolveDbTable(base, world, RVA_DB_BuildingLevels);
            out->building_key_found = (tbl != nullptr && DbFindRecord(base, tbl, building_key) != nullptr);
        }
        if (want_buildables && !out->is_constructing) {
            DumpSlotBuildablesJson(base, site, out->buildable_json, sizeof(out->buildable_json),
                                   out->buildable_cost_json, sizeof(out->buildable_cost_json));
            out->probed_buildables = true;
        }
        std::snprintf(err_out, err_cap, "ok");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap, "SEH exception 0x%08lX during probe_slot", GetExceptionCode());
        return 0;
    }
}

struct FactionFinanceInfo {
    int32_t income;
    int32_t expenses;
    int32_t net_income;
};

int SehProbeFactionFinance(uintptr_t base, void* faction, FactionFinanceInfo* out,
                           char* err_out, size_t err_cap) {
    std::memset(out, 0, sizeof(*out));
    __try {
        if (!IsAlignedPtr(faction)) {
            std::snprintf(err_out, err_cap, "invalid faction pointer");
            return 0;
        }
        const auto get_cur = reinterpret_cast<fn_Econ_GetCurrent>(base + RVA_Econ_GetCurrent);
        const auto get_inc = reinterpret_cast<fn_Econ_GetInt>(base + RVA_Econ_RecurringIncome);
        const auto get_exp = reinterpret_cast<fn_Econ_GetInt>(base + RVA_Econ_RecurringExpense);
        void* econ_mgr = static_cast<uint8_t*>(faction) + OFF_Faction_Economics;
        void* summary = get_cur(econ_mgr);
        if (!IsAlignedPtr(summary)) {
            std::snprintf(err_out, err_cap, "faction economics summary is null");
            return 0;
        }
        const int32_t inc = get_inc(summary);
        const int32_t exp = get_exp(summary);
        out->income = inc;
        out->expenses = exp;
        out->net_income = inc - exp;
        std::snprintf(err_out, err_cap, "ok");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap, "SEH exception 0x%08lX during probe_faction_finance", GetExceptionCode());
        return 0;
    }
}

int SehAttackGarrison(uintptr_t base, void* world, void* attacker_char, void* garrison_res,
                      char* msg_out, size_t msg_cap) {
    __try {
        if (!IsAlignedPtr(world) || !IsAlignedPtr(attacker_char) || !IsAlignedPtr(garrison_res)) {
            std::snprintf(msg_out, msg_cap, "invalid world, attacker_char, or garrison_residence pointer");
            return 0;
        }
        void* move_mgr = *reinterpret_cast<void**>(static_cast<uint8_t*>(world) + OFF_World_MoveOrderMgr);
        if (!IsAlignedPtr(move_mgr)) {
            std::snprintf(msg_out, msg_cap, "world MoveOrderManager pointer is null");
            return 0;
        }
        const auto make_handle = reinterpret_cast<fn_MakeCharHandle>(base + RVA_MakeCharHandle);
        const auto weakref_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
        const auto mark_cmd = reinterpret_cast<fn_Faction_MarkCommanded>(base + RVA_Faction_MarkCommanded);
        const auto attack_gar = reinterpret_cast<fn_MoveOrderMgr_AttackGarrison>(base + RVA_MoveOrderMgr_AttackGarrison);

        TwCharHandle handle = {};
        make_handle(&handle, attacker_char);
        if (!IsAlignedPtr(handle.primary)) {
            std::snprintf(msg_out, msg_cap, "failed to resolve attacker force handle");
            return 0;
        }
        void* fac = weakref_get(static_cast<uint8_t*>(attacker_char) + OFF_Char_FactionRef);
        if (IsAlignedPtr(fac)) {
            mark_cmd(fac);
        }
        const bool accepted = attack_gar(move_mgr, &handle, garrison_res, 0, 0, 0, 0, 11, 0);
        if (!accepted) {
            std::snprintf(msg_out, msg_cap, "MoveOrderMgr::AttackGarrison returned false");
            return 0;
        }
        std::snprintf(msg_out, msg_cap, "dispatched MoveOrderMgr::AttackGarrison");
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during attack_garrison", GetExceptionCode());
        return 0;
    }
}

int SehConstructBuilding(uintptr_t base, void* world, void* slot, const char* building_key,
                         char* msg_out, size_t msg_cap) {
    __try {
        void* tbl = ResolveDbTable(base, world, RVA_DB_BuildingLevels);
        if (!tbl) {
            std::snprintf(msg_out, msg_cap, "failed to resolve DB_BuildingLevels from world");
            return 0;
        }
        void* building_level = DbFindRecord(base, tbl, building_key);
        if (!building_level) {
            std::snprintf(msg_out, msg_cap, "unknown building_level key: %s", building_key);
            return 0;
        }

        void* site = *reinterpret_cast<void**>(static_cast<uint8_t*>(slot) + OFF_Slot_Site);
        if (!IsAlignedPtr(site)) {
            std::snprintf(msg_out, msg_cap, "slot site pointer is null or invalid");
            return 0;
        }

        void* before_proj = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        void* before_bld = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Building);
        if (IsAlignedPtr(before_proj)) {
            std::snprintf(msg_out, msg_cap, "slot is already under construction (project=0x%08lX)",
                          static_cast<unsigned long>(reinterpret_cast<uintptr_t>(before_proj)));
            return 0;
        }

        const auto construct_fn = reinterpret_cast<fn_Site_Construct>(base + RVA_Site_Construct);
        construct_fn(site, building_level);

        void* after_proj = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        void* after_bld = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Building);
        if (IsAlignedPtr(after_proj) || after_proj != before_proj || after_bld != before_bld) {
            std::snprintf(msg_out, msg_cap, "started building=%s project=0x%08lX",
                          building_key, static_cast<unsigned long>(reinterpret_cast<uintptr_t>(after_proj)));
            return 1;
        }

        std::snprintf(msg_out, msg_cap,
                      "engine rejected construction for %s (check treasury, prereqs, slot chain, or faction ownership)",
                      building_key);
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during construct_building", GetExceptionCode());
        return 0;
    }
}

int SehCancelConstruction(uintptr_t base, void* slot, char* msg_out, size_t msg_cap) {
    __try {
        void* site = *reinterpret_cast<void**>(static_cast<uint8_t*>(slot) + OFF_Slot_Site);
        if (!IsAlignedPtr(site)) {
            std::snprintf(msg_out, msg_cap, "slot site pointer is null or invalid");
            return 0;
        }
        const uintptr_t vt = *reinterpret_cast<uintptr_t*>(site);
        if (vt != base + RVA_VT_RegionSite) {
            std::snprintf(msg_out, msg_cap, "not a region building site (vtable rva=0x%08lX)",
                          static_cast<unsigned long>(vt - base));
            return 0;
        }
        void** proj_ptr = reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        if (!IsAlignedPtr(*proj_ptr)) {
            std::snprintf(msg_out, msg_cap, "slot has no active project");
            return 0;
        }
        char key[128] = {};
        const char* kind = ReadProject(base, *proj_ptr, key, sizeof(key));
        using fn_Site_Cancel = void(__thiscall*)(void*, int);
        reinterpret_cast<fn_Site_Cancel>((*reinterpret_cast<void***>(site))[OFF_Site_Vtbl_Cancel / 4])(site, 1);
        if (*proj_ptr != nullptr) {
            std::snprintf(msg_out, msg_cap, "engine kept the project (%s %s)", kind, key);
            return 0;
        }
        std::snprintf(msg_out, msg_cap, "cancelled %s %s", kind, key);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during cancel_construction", GetExceptionCode());
        return 0;
    }
}

int SehRepairBuilding(void* slot, char* msg_out, size_t msg_cap) {
    __try {
        void* site = *reinterpret_cast<void**>(static_cast<uint8_t*>(slot) + OFF_Slot_Site);
        if (!IsAlignedPtr(site)) {
            std::snprintf(msg_out, msg_cap, "slot site pointer is null or invalid");
            return 0;
        }
        void* bld = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Building);
        if (!IsAlignedPtr(bld)) {
            std::snprintf(msg_out, msg_cap, "slot has no building to repair");
            return 0;
        }
        void* before_proj = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        if (IsAlignedPtr(before_proj)) {
            std::snprintf(msg_out, msg_cap, "slot already has an active project (project=0x%08lX)",
                          static_cast<unsigned long>(reinterpret_cast<uintptr_t>(before_proj)));
            return 0;
        }
        void** vtbl = *reinterpret_cast<void***>(site);
        if (!IsAlignedPtr(vtbl)) {
            std::snprintf(msg_out, msg_cap, "slot site vtable is invalid");
            return 0;
        }
        // CCQ_REGION_BUILDING_REPAIR (0x00AE382A): jumps to site->vtable[0x20] with 0 args.
        using fn_Site_Repair = void(__thiscall*)(void*);
        const auto repair_fn = reinterpret_cast<fn_Site_Repair>(vtbl[0x20 / sizeof(void*)]);
        repair_fn(site);

        void* after_proj = *reinterpret_cast<void**>(static_cast<uint8_t*>(site) + OFF_Site_Project);
        if (IsAlignedPtr(after_proj) && after_proj != before_proj) {
            std::snprintf(msg_out, msg_cap, "started repair project=0x%08lX",
                          static_cast<unsigned long>(reinterpret_cast<uintptr_t>(after_proj)));
            return 1;
        }
        std::snprintf(msg_out, msg_cap, "dispatched site repair");
        return 2;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during repair_building", GetExceptionCode());
        return 0;
    }
}

struct RecruitProbeInfo {
    bool has_force;
    bool can_init_recruit;
    bool has_ext;
    bool has_obj8b;
    bool vtable_matches;
    bool obj8b_force_matches;
    bool try_recruit_slot_matches;
    bool unit_key_found;
    bool is_settled;
    bool is_navy;
    uintptr_t char_ptr;
    uintptr_t force_ptr;
    uintptr_t obj8b_ptr;
    uintptr_t region_ptr;
    uintptr_t province_ptr;
    uintptr_t faction_province_ptr;
    char pool_json[4096];
};

bool ValidateObj8bPtr(uintptr_t base, void* obj8b, bool settled, bool is_navy,
                      void* force, void* faction, void* fp,
                      bool* out_vtbl_ok, bool* out_slot_ok, bool* out_owner_ok,
                      char* err_out, size_t err_cap) {
    *out_vtbl_ok = false;
    *out_slot_ok = false;
    *out_owner_ok = false;
    if (!IsAlignedPtr(obj8b)) {
        if (err_out) std::snprintf(err_out, err_cap, "obj8b recruitment manager pointer is null");
        return false;
    }
    uintptr_t* vtbl = *reinterpret_cast<uintptr_t**>(obj8b);
    if (!IsAlignedPtr(vtbl)) {
        if (err_out) std::snprintf(err_out, err_cap, "obj8b vtable pointer invalid");
        return false;
    }
    const uintptr_t vtbl_addr = reinterpret_cast<uintptr_t>(vtbl);
    if (!settled) {
        *out_vtbl_ok = (vtbl_addr == base + RVA_Obj8b_VtableForce || vtbl_addr == base + RVA_Obj8b_VtableBase);
        *out_slot_ok = (vtbl[OFF_Obj8b_Vtbl_TryRecruit / 4] == base + RVA_Obj8b_TryRecruit ||
                        vtbl[OFF_Obj8b_Vtbl_TryRecruit / 4] == base + RVA_Obj8b_BaseTryRecruit);
        void* back_force = *reinterpret_cast<void**>(static_cast<uint8_t*>(obj8b) + OFF_Obj8b_Force);
        *out_owner_ok = (back_force == force);
    } else {
        const uintptr_t exp_vtbl = is_navy
            ? (base + RVA_Obj8b_VtableSettledNaval)
            : (base + RVA_Obj8b_VtableSettledLand);
        *out_vtbl_ok = (vtbl_addr == exp_vtbl || vtbl_addr == base + RVA_Obj8b_VtableBase);
        *out_slot_ok = (vtbl[OFF_Obj8b_Vtbl_TryRecruit / 4] == base + RVA_Obj8b_BaseTryRecruit);
        void* back_owner = *reinterpret_cast<void**>(static_cast<uint8_t*>(obj8b) + OFF_Obj8b_Force);
        void* back_fac = *reinterpret_cast<void**>(static_cast<uint8_t*>(obj8b) + OFF_Obj8b_Faction);
        *out_owner_ok = (back_owner == fp && (!IsAlignedPtr(faction) || back_fac == faction));
    }
    if (!*out_vtbl_ok) {
        if (err_out) {
            std::snprintf(err_out, err_cap, "unexpected obj8b vtable RVA 0x%08X",
                          static_cast<unsigned>(vtbl_addr - base));
        }
        return false;
    }
    if (!*out_slot_ok) {
        if (err_out) std::snprintf(err_out, err_cap, "obj8b vtable[0x3C] mismatch");
        return false;
    }
    if (!*out_owner_ok) {
        if (err_out) std::snprintf(err_out, err_cap, "obj8b owner/faction backpointer mismatch");
        return false;
    }
    return true;
}

void* ResolveSettledObj8b(uintptr_t base, void* ch, void* force, bool is_navy,
                          uintptr_t* region_out, uintptr_t* prov_out, uintptr_t* fp_out,
                          void** faction_out, char* err_out, size_t err_cap) {
    const auto weakref_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
    void* faction = weakref_get(static_cast<uint8_t*>(force) + OFF_Force_FactionRef);
    if (faction_out) *faction_out = faction;
    if (!IsAlignedPtr(faction)) {
        if (err_out) std::snprintf(err_out, err_cap, "force has no owning faction");
        return nullptr;
    }
    void* region = weakref_get(static_cast<uint8_t*>(ch) + OFF_Char_RegionRef);
    if (region_out) *region_out = reinterpret_cast<uintptr_t>(region);
    if (!IsAlignedPtr(region)) {
        if (err_out) std::snprintf(err_out, err_cap, "character is not inside any region");
        return nullptr;
    }
    void* province = weakref_get(static_cast<uint8_t*>(region) + OFF_Region_ProvinceRef);
    if (prov_out) *prov_out = reinterpret_cast<uintptr_t>(province);
    if (!IsAlignedPtr(province)) {
        if (err_out) std::snprintf(err_out, err_cap, "current region has no province (at sea?)");
        return nullptr;
    }
    if (!is_navy) {
        const auto lookup_fp = reinterpret_cast<fn_LookupFactionProvince>(base + RVA_LookupFactionProvince);
        void* fp = lookup_fp(province, faction);
        if (fp_out) *fp_out = reinterpret_cast<uintptr_t>(fp);
        if (!IsAlignedPtr(fp)) {
            if (err_out) std::snprintf(err_out, err_cap, "faction owns no province recruitment manager in current province");
            return nullptr;
        }
        return *reinterpret_cast<void**>(static_cast<uint8_t*>(fp) + OFF_FactionProvince_Obj8b);
    }
    const auto lookup_fpn = reinterpret_cast<fn_LookupFactionProvince>(base + RVA_LookupFactionProvinceNaval);
    void* fpn = lookup_fpn(province, faction);
    if (fp_out) *fp_out = reinterpret_cast<uintptr_t>(fpn);
    if (!IsAlignedPtr(fpn)) {
        if (err_out) std::snprintf(err_out, err_cap, "faction owns no naval province recruitment manager in current province");
        return nullptr;
    }
    return *reinterpret_cast<void**>(static_cast<uint8_t*>(fpn) + OFF_FactionProvinceNaval_Obj8b);
}

void DumpRecruitPoolJson(uintptr_t base, void* obj8b, void* ch, char* out, size_t cap) {
    if (!out || cap < 4) return;
    std::snprintf(out, cap, "[]");
    if (!IsAlignedPtr(obj8b) || !IsAlignedPtr(ch)) return;
    uintptr_t* vtbl = *reinterpret_cast<uintptr_t**>(obj8b);
    if (!IsAlignedPtr(vtbl) || vtbl[OFF_Obj8b_Vtbl_PopulatePool / 4] == 0) return;

    const auto pop_pool = reinterpret_cast<fn_Obj8b_PopulatePool>(vtbl[OFF_Obj8b_Vtbl_PopulatePool / 4]);
    const auto pool_dtor = reinterpret_cast<fn_PoolVector_dtor>(base + RVA_PoolVector_dtor);
    TwPoolVector pool = {};
    pop_pool(obj8b, &pool, ch);

    size_t pos = 0;
    out[pos++] = '[';
    bool first = true;
    const uint32_t max_entries = pool.count > 64 ? 64 : pool.count;
    if (pool.data && max_entries > 0) {
        for (uint32_t i = 0; i < max_entries; ++i) {
            const uint8_t* entry = pool.data + i * SIZE_PoolEntry;
            const uint32_t cost = *reinterpret_cast<const uint32_t*>(entry + OFF_PoolEntry_Cost);
            const uint32_t flags = *reinterpret_cast<const uint32_t*>(entry + OFF_PoolEntry_Flags);
            void* main_unit = *reinterpret_cast<void* const*>(entry + OFF_PoolEntry_MainUnit);
            if (!IsAlignedPtr(main_unit)) continue;
            const uint32_t klen = *reinterpret_cast<const uint32_t*>(main_unit);
            const char* kptr = *reinterpret_cast<const char* const*>(
                static_cast<const uint8_t*>(main_unit) + 8);
            if (!kptr || klen == 0 || klen >= 128) continue;
            char key_buf[128] = {};
            for (uint32_t c = 0; c < klen && c + 1 < sizeof(key_buf); ++c) {
                const char ch_b = kptr[c];
                key_buf[c] = (ch_b == '"' || ch_b == '\\' || ch_b < 0x20) ? '_' : ch_b;
            }
            if (pos + 200 >= cap) break;
            pos += static_cast<size_t>(std::snprintf(
                out + pos, cap - pos, "%s{\"key\":\"%s\",\"cost\":%u,\"flags\":%u}",
                first ? "" : ",", key_buf, cost, flags));
            first = false;
        }
    }
    if (pos + 2 <= cap) {
        out[pos++] = ']';
        out[pos] = '\0';
    } else {
        out[cap - 2] = ']';
        out[cap - 1] = '\0';
    }
    pool_dtor(&pool);
}

int SehProbeRecruit(uintptr_t base, void* world, void* ch, const char* unit_key,
                    RecruitProbeInfo* out, char* err_out, size_t err_cap) {
    std::memset(out, 0, sizeof(*out));
    std::snprintf(out->pool_json, sizeof(out->pool_json), "[]");
    out->char_ptr = reinterpret_cast<uintptr_t>(ch);
    __try {
        if (unit_key && unit_key[0]) {
            void* tbl = ResolveDbTable(base, world, RVA_DB_MainUnits);
            out->unit_key_found = (tbl != nullptr && DbFindRecord(base, tbl, unit_key) != nullptr);
        }

        const auto weakref_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
        void* force = weakref_get(static_cast<uint8_t*>(ch) + OFF_Char_ForceRef);
        out->force_ptr = reinterpret_cast<uintptr_t>(force);
        out->has_force = IsAlignedPtr(force);
        if (!out->has_force) {
            std::snprintf(err_out, err_cap, "character has no military force");
            return 1;
        }

        out->is_navy = (*reinterpret_cast<const uint8_t*>(static_cast<const uint8_t*>(force) + OFF_Force_IsNavy) != 0);
        const auto can_init = reinterpret_cast<fn_CanInitRecruit>(base + RVA_CanInitRecruit);
        out->can_init_recruit = can_init(force);

        void* ext = *reinterpret_cast<void**>(static_cast<uint8_t*>(force) + OFF_Force_RecruitExt);
        out->has_ext = IsAlignedPtr(ext);
        void* obj8b = nullptr;
        void* faction = nullptr;
        void* fp = nullptr;
        if (out->has_ext) {
            obj8b = *reinterpret_cast<void**>(static_cast<uint8_t*>(ext) + OFF_RecruitExt_Obj8b);
        } else {
            // A faction that began as a horde keeps "can init" after it settles; land it owns here decides.
            obj8b = ResolveSettledObj8b(
                base, ch, force, out->is_navy,
                &out->region_ptr, &out->province_ptr, &out->faction_province_ptr,
                &faction, err_out, err_cap);
            fp = reinterpret_cast<void*>(out->faction_province_ptr);
            out->is_settled = !out->can_init_recruit || IsAlignedPtr(obj8b);
            if (!out->is_settled) err_out[0] = '\0';
        }

        out->obj8b_ptr = reinterpret_cast<uintptr_t>(obj8b);
        out->has_obj8b = IsAlignedPtr(obj8b);
        if (out->has_obj8b) {
            char vmsg[256] = {};
            const bool valid = ValidateObj8bPtr(
                base, obj8b, out->is_settled, out->is_navy, force, faction, fp,
                &out->vtable_matches, &out->try_recruit_slot_matches, &out->obj8b_force_matches,
                vmsg, sizeof(vmsg));
            if (valid) {
                DumpRecruitPoolJson(base, obj8b, ch, out->pool_json, sizeof(out->pool_json));
            }
        }
        if (err_out[0] == '\0') {
            std::snprintf(err_out, err_cap, "ok");
        }
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap, "SEH exception 0x%08lX during probe_character_recruit", GetExceptionCode());
        return 0;
    }
}

int SehRecruitUnit(uintptr_t base, void* world, void* ch, const char* unit_key,
                   char* msg_out, size_t msg_cap) {
    __try {
        void* tbl = ResolveDbTable(base, world, RVA_DB_MainUnits);
        if (!tbl) {
            std::snprintf(msg_out, msg_cap, "failed to resolve DB_MainUnits from world");
            return 0;
        }
        void* main_unit = DbFindRecord(base, tbl, unit_key);
        if (!main_unit) {
            std::snprintf(msg_out, msg_cap, "unknown main_unit key: %s", unit_key);
            return 0;
        }

        const auto weakref_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
        void* force = weakref_get(static_cast<uint8_t*>(ch) + OFF_Char_ForceRef);
        if (!IsAlignedPtr(force)) {
            std::snprintf(msg_out, msg_cap, "character has no military force");
            return 0;
        }

        const bool is_navy =
            (*reinterpret_cast<const uint8_t*>(static_cast<const uint8_t*>(force) + OFF_Force_IsNavy) != 0);
        void* ext = *reinterpret_cast<void**>(static_cast<uint8_t*>(force) + OFF_Force_RecruitExt);
        void* obj8b = nullptr;
        void* faction = nullptr;
        void* fp = nullptr;
        bool is_settled = false;

        if (IsAlignedPtr(ext)) {
            obj8b = *reinterpret_cast<void**>(static_cast<uint8_t*>(ext) + OFF_RecruitExt_Obj8b);
        } else {
            // Land the faction owns here comes first: giving a settled faction's army a horde camp ends its MUSTER
            // and the game then refuses every recruit (live 27 Dec 2026, Visigoths).
            const auto can_init = reinterpret_cast<fn_CanInitRecruit>(base + RVA_CanInitRecruit);
            uintptr_t reg_p = 0, prov_p = 0, fp_p = 0;
            obj8b = ResolveSettledObj8b(
                base, ch, force, is_navy,
                &reg_p, &prov_p, &fp_p, &faction, msg_out, msg_cap);
            if (!IsAlignedPtr(obj8b) && can_init(force)) {
                msg_out[0] = '\0';
                const auto ensure_ext = reinterpret_cast<fn_EnsureRecruitExt>(base + RVA_EnsureRecruitExt);
                ensure_ext(force);
                ext = *reinterpret_cast<void**>(static_cast<uint8_t*>(force) + OFF_Force_RecruitExt);
                if (!IsAlignedPtr(ext)) {
                    std::snprintf(msg_out, msg_cap, "recruitment extension remained null after EnsureRecruitExt");
                    return 0;
                }
                obj8b = *reinterpret_cast<void**>(static_cast<uint8_t*>(ext) + OFF_RecruitExt_Obj8b);
            } else {
                is_settled = true;
                fp = reinterpret_cast<void*>(fp_p);
                if (!IsAlignedPtr(obj8b)) {
                    if (msg_out[0] == '\0') {
                        std::snprintf(msg_out, msg_cap, "settled province obj8b pointer is null");
                    }
                    return 0;
                }
            }
        }

        bool vtbl_ok = false, slot_ok = false, owner_ok = false;
        if (!ValidateObj8bPtr(base, obj8b, is_settled, is_navy, force, faction, fp,
                              &vtbl_ok, &slot_ok, &owner_ok, msg_out, msg_cap)) {
            return 0;
        }

        uintptr_t* vtbl = *reinterpret_cast<uintptr_t**>(obj8b);
        const auto try_recruit = reinterpret_cast<fn_Obj8b_TryRecruit>(vtbl[OFF_Obj8b_Vtbl_TryRecruit / 4]);
        void* item = try_recruit(obj8b, main_unit, ch);
        if (item != nullptr) {
            std::snprintf(msg_out, msg_cap, "queued unit=%s mode=%s item=0x%08X",
                          unit_key, is_settled ? (is_navy ? "settled_naval" : "settled_land") : "horde",
                          static_cast<unsigned>(reinterpret_cast<uintptr_t>(item)));
            return 1;
        }

        std::snprintf(msg_out, msg_cap,
                      "engine rejected recruitment for %s (mode=%s; check stance/muster, treasury, building prereqs, army cap, queue limit, or pool)",
                      unit_key, is_settled ? (is_navy ? "settled_naval" : "settled_land") : "horde");
        return 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during recruit_unit", GetExceptionCode());
        return 0;
    }
}

int PushBoolMsg(lua_State* L, bool ok, const char* msg) {
    g_state.lua.pushboolean(L, ok ? 1 : 0);
    g_state.lua.pushstring(L, msg);
    return 2;
}

int __cdecl l_save_experiment_checkpoint(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    wchar_t enabled[2] = {};
    if (GetEnvironmentVariableW(L"ATTILA_VANILLA_ROMAN100_V2_CHECKPOINT", enabled, _countof(enabled)) != 1 ||
        enabled[0] != L'1') {
        return PushBoolMsg(L, false, "experiment checkpoint saving was not enabled at launch");
    }
    if (g_state.lua.gettop(L) != 1) {
        return PushBoolMsg(L, false, "expected (model); checkpoint destination is fixed");
    }

    char error[200] = {};
    const void* world = SehUnwrapUdDiag(L, 1, "model", error, sizeof(error));
    if (!world) return PushBoolMsg(L, false, error);

    wchar_t path[MAX_PATH] = {};
    constexpr DWORD path_cap = _countof(path) - _countof(kCheckpointRelativePath) + 1;
    const DWORD path_len = GetEnvironmentVariableW(L"APPDATA", path, path_cap);
    if (!path_len || path_len >= path_cap) {
        return PushBoolMsg(L, false, "cannot resolve the experiment checkpoint path");
    }
    std::memcpy(path + path_len, kCheckpointRelativePath, sizeof(kCheckpointRelativePath));
    if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND) {
        return PushBoolMsg(L, false, "checkpoint exists or its location could not be checked");
    }

    // Verified against the Steam engine hash and the stock save caller at RVA 0x1614C4B.
    static constexpr uint8_t prologue[] = {
        0x81, 0xEC, 0xFC, 0x01, 0x00, 0x00, 0x53, 0x55, 0x56, 0x8B, 0xB4, 0x24,
    };
    struct CampaignUniString {
        uint32_t length;
        uint32_t capacity;
        const wchar_t* data;
    };
    static_assert(sizeof(CampaignUniString) == 12);
    using SaveGame = bool(__thiscall*)(void*, const CampaignUniString*, void*, char, char);
    constexpr auto stem_len = static_cast<uint32_t>(_countof(kCheckpointStem) - 1);
    const CampaignUniString name{stem_len, stem_len, kCheckpointStem};

    __try {
        const uintptr_t base = g_state.base;
        const uintptr_t save_addr = base + RVA_CampaignEnv_SaveGame;
        if (std::memcmp(reinterpret_cast<const void*>(save_addr), prologue, sizeof(prologue)) != 0) {
            return PushBoolMsg(L, false, "campaign save function prologue differs from the verified build");
        }
        const uintptr_t campaign = *reinterpret_cast<const uintptr_t*>(base + RVA_GlobalCampaign);
        if (!IsAlignedPtr(reinterpret_cast<const void*>(campaign))) {
            return PushBoolMsg(L, false, "campaign is unavailable");
        }
        const uintptr_t env = *reinterpret_cast<const uintptr_t*>(campaign + OFF_Campaign_Env);
        if (!IsAlignedPtr(reinterpret_cast<const void*>(env)) ||
            *reinterpret_cast<const void* const*>(env + OFF_CampaignEnv_World) != world) {
            return PushBoolMsg(L, false, "campaign environment does not belong to the live Lua model");
        }
        const auto save = reinterpret_cast<SaveGame>(save_addr);
        if (!save(reinterpret_cast<void*>(env), &name, nullptr, 0, 0)) {
            return PushBoolMsg(L, false, "campaign engine rejected the checkpoint");
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(error, sizeof(error), "SEH exception 0x%08lX saving the checkpoint", GetExceptionCode());
        return PushBoolMsg(L, false, error);
    }
    if (GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES) {
        return PushBoolMsg(L, false, "campaign engine reported success but the checkpoint file is missing");
    }
    return PushBoolMsg(L, true, "AI_TEST_VANILLA_ROMAN100_V2_ENGINE_CHECKPOINT.save");
}

void SetTableBool(lua_State* L, int tbl_idx, const char* key, bool val) {
    g_state.lua.pushboolean(L, val ? 1 : 0);
    g_state.lua.setfield(L, tbl_idx < 0 ? tbl_idx - 1 : tbl_idx, key);
}

void SetTableStr(lua_State* L, int tbl_idx, const char* key, const char* val) {
    g_state.lua.pushstring(L, val);
    g_state.lua.setfield(L, tbl_idx < 0 ? tbl_idx - 1 : tbl_idx, key);
}

void SetTableHex(lua_State* L, int tbl_idx, const char* key, uintptr_t val) {
    char buf[32] = {};
    std::snprintf(buf, sizeof(buf), "0x%08X", static_cast<unsigned>(val));
    SetTableStr(L, tbl_idx, key, buf);
}

int __cdecl l_version(lua_State* L) {
    EnsureInit();
    g_state.lua.pushboolean(L, g_state.ok ? 1 : 0);
    g_state.lua.createtable(L, 0, 5);
    SetTableStr(L, -1, "abi_version", "1.0");
    SetTableBool(L, -1, "engine_sha256_ok", g_state.ok);
    SetTableHex(L, -1, "engine_base", g_state.base);
    SetTableStr(L, -1, "sha256", g_state.sha256_hex);
    SetTableStr(L, -1, "status", g_state.status);
    return 2;
}

int __cdecl l_probe_slot(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    const int argc = g_state.lua.gettop(L);
    if (argc < 2) return PushBoolMsg(L, false, "expected (model, slot [, building_key])");

    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* slot = SehUnwrapUdDiag(L, 2, "slot", ud_err, sizeof(ud_err));
    if (!slot) return PushBoolMsg(L, false, ud_err);

    const char* bkey = nullptr;
    if (argc >= 3 && g_state.lua.type(L, 3) == kLuaTString) {
        size_t len = 0;
        bkey = g_state.lua.tolstring(L, 3, &len);
    }
    bool want_buildables = false;
    if (argc >= 4 && g_state.lua.type(L, 4) == kLuaTString) {
        size_t len4 = 0;
        const char* mode = g_state.lua.tolstring(L, 4, &len4);
        want_buildables = (mode && len4 > 0);
    }

    SlotProbeInfo info = {};
    char msg[256] = {};
    if (!SehProbeSlot(g_state.base, world, slot, bkey, want_buildables, &info, msg, sizeof(msg))) {
        return PushBoolMsg(L, false, msg);
    }

    g_state.lua.pushboolean(L, 1);
    g_state.lua.createtable(L, 0, 13);
    SetTableBool(L, -1, "has_site", info.has_site);
    SetTableBool(L, -1, "has_building", info.has_building);
    SetTableBool(L, -1, "is_constructing", info.is_constructing);
    SetTableBool(L, -1, "building_key_found", info.building_key_found);
    SetTableBool(L, -1, "probed_buildables", info.probed_buildables);
    SetTableHex(L, -1, "slot_ptr", info.slot_ptr);
    SetTableHex(L, -1, "site_ptr", info.site_ptr);
    SetTableHex(L, -1, "project_ptr", info.project_ptr);
    SetTableHex(L, -1, "building_ptr", info.building_ptr);
    if (info.probed_buildables) {
        SetTableStr(L, -1, "buildable_json", info.buildable_json);
        SetTableStr(L, -1, "buildable_cost_json", info.buildable_cost_json);
    }
    if (info.project_kind) {
        SetTableStr(L, -1, "project_kind", info.project_kind);
        SetTableStr(L, -1, "project_key", info.project_key);
    }
    SetTableStr(L, -1, "status", msg);
    return 2;
}

int __cdecl l_probe_faction_finance(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, faction)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* faction = SehUnwrapUdDiag(L, 2, "faction", ud_err, sizeof(ud_err));
    if (!faction) return PushBoolMsg(L, false, ud_err);

    FactionFinanceInfo info = {};
    char msg[256] = {};
    if (!SehProbeFactionFinance(g_state.base, faction, &info, msg, sizeof(msg))) {
        return PushBoolMsg(L, false, msg);
    }
    char out_json[192] = {};
    std::snprintf(out_json, sizeof(out_json),
                  "{\"income\":%d,\"expenses\":%d,\"net_income\":%d}",
                  info.income, info.expenses, info.net_income);
    return PushBoolMsg(L, true, out_json);
}

int __cdecl l_attack_garrison(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 3) {
        return PushBoolMsg(L, false, "expected (model, attacker_char, garrison_residence)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* attacker = SehUnwrapUdDiag(L, 2, "attacker_char", ud_err, sizeof(ud_err));
    if (!attacker) return PushBoolMsg(L, false, ud_err);
    void* gar = SehUnwrapUdDiag(L, 3, "garrison_residence", ud_err, sizeof(ud_err));
    if (!gar) return PushBoolMsg(L, false, ud_err);

    char msg[256] = {};
    const int ok = SehAttackGarrison(g_state.base, world, attacker, gar, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_construct_building(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    if (g_state.lua.gettop(L) < 3) {
        return PushBoolMsg(L, false, "expected (model, slot, building_key)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* slot = SehUnwrapUdDiag(L, 2, "slot", ud_err, sizeof(ud_err));
    if (!slot) return PushBoolMsg(L, false, ud_err);
    if (g_state.lua.type(L, 3) != kLuaTString) {
        return PushBoolMsg(L, false, "arg 3 (building_key) must be a string");
    }
    size_t len = 0;
    const char* key = g_state.lua.tolstring(L, 3, &len);
    if (!key || len == 0) {
        return PushBoolMsg(L, false, "building_key must not be empty");
    }

    char msg[256] = {};
    const int ok = SehConstructBuilding(g_state.base, world, slot, key, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_cancel_construction(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, slot)");
    }
    char ud_err[192] = {};
    void* slot = SehUnwrapUdDiag(L, 2, "slot", ud_err, sizeof(ud_err));
    if (!slot) return PushBoolMsg(L, false, ud_err);

    char msg[256] = {};
    const int ok = SehCancelConstruction(g_state.base, slot, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_repair_building(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, slot)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* slot = SehUnwrapUdDiag(L, 2, "slot", ud_err, sizeof(ud_err));
    if (!slot) return PushBoolMsg(L, false, ud_err);

    char msg[256] = {};
    const int ok = SehRepairBuilding(slot, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_probe_character_recruit(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    const int argc = g_state.lua.gettop(L);
    if (argc < 2) return PushBoolMsg(L, false, "expected (model, character [, unit_key])");

    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "character", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    const char* ukey = nullptr;
    if (argc >= 3 && g_state.lua.type(L, 3) == kLuaTString) {
        size_t len = 0;
        ukey = g_state.lua.tolstring(L, 3, &len);
    }

    RecruitProbeInfo info = {};
    char msg[256] = {};
    if (!SehProbeRecruit(g_state.base, world, ch, ukey, &info, msg, sizeof(msg))) {
        return PushBoolMsg(L, false, msg);
    }

    g_state.lua.pushboolean(L, 1);
    g_state.lua.createtable(L, 0, 17);
    SetTableBool(L, -1, "has_force", info.has_force);
    SetTableBool(L, -1, "can_init_recruit", info.can_init_recruit);
    SetTableBool(L, -1, "has_ext", info.has_ext);
    SetTableBool(L, -1, "has_obj8b", info.has_obj8b);
    SetTableBool(L, -1, "vtable_matches", info.vtable_matches);
    SetTableBool(L, -1, "obj8b_force_matches", info.obj8b_force_matches);
    SetTableBool(L, -1, "try_recruit_slot_matches", info.try_recruit_slot_matches);
    SetTableBool(L, -1, "unit_key_found", info.unit_key_found);
    SetTableBool(L, -1, "is_settled", info.is_settled);
    SetTableBool(L, -1, "is_navy", info.is_navy);
    SetTableHex(L, -1, "char_ptr", info.char_ptr);
    SetTableHex(L, -1, "force_ptr", info.force_ptr);
    SetTableHex(L, -1, "obj8b_ptr", info.obj8b_ptr);
    SetTableHex(L, -1, "region_ptr", info.region_ptr);
    SetTableHex(L, -1, "province_ptr", info.province_ptr);
    SetTableHex(L, -1, "faction_province_ptr", info.faction_province_ptr);
    SetTableStr(L, -1, "pool_json", info.pool_json);
    SetTableStr(L, -1, "status", msg);
    return 2;
}

int __cdecl l_recruit_unit(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);

    if (g_state.lua.gettop(L) < 3) {
        return PushBoolMsg(L, false, "expected (model, character, unit_key)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "character", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);
    if (g_state.lua.type(L, 3) != kLuaTString) {
        return PushBoolMsg(L, false, "arg 3 (unit_key) must be a string");
    }
    size_t len = 0;
    const char* key = g_state.lua.tolstring(L, 3, &len);
    if (!key || len == 0) {
        return PushBoolMsg(L, false, "unit_key must not be empty");
    }

    char msg[256] = {};
    const int ok = SehRecruitUnit(g_state.base, world, ch, key, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

// ---------------------------------------------------------------------------
// Native Diplomacy (Negotiation builder + CAI_RespondToNeg interception)
// ---------------------------------------------------------------------------

constexpr size_t kMaxIncomingOffers = 32;
constexpr size_t kMaxDealActions = 28;

struct CapturedDeal {
    char proposer[64];
    char recipient[64];
    char types_csv[256];
    int32_t score_x100;
    bool has_score;
};

struct PaymentTerms {
    int32_t offer_gold;
    int32_t demand_gold;
};

constexpr int32_t EncodeLumpSumPayment(int32_t offered, int32_t demanded, bool proposer_is_a) {
    // Match the engine's payer convention: negative debits faction A, positive debits faction B.
    if (offered > 0) return proposer_is_a ? -offered : offered;
    if (demanded > 0) return proposer_is_a ? demanded : -demanded;
    return 0;
}

constexpr PaymentTerms DecodeLumpSumPayment(int32_t signed_gold, int32_t mode, bool proposer_is_a) {
    if (mode != kLumpSumPayment || signed_gold == 0 || signed_gold == INT32_MIN) return {};
    // The engine debits faction B for positive amounts and faction A for negative amounts.
    const bool proposer_pays = (signed_gold < 0) == proposer_is_a;
    const int32_t amount = signed_gold < 0 ? -signed_gold : signed_gold;
    return proposer_pays ? PaymentTerms{amount, 0} : PaymentTerms{0, amount};
}

static_assert(DecodeLumpSumPayment(-4000, kLumpSumPayment, true).offer_gold == 4000);
static_assert(DecodeLumpSumPayment(4000, kLumpSumPayment, false).offer_gold == 4000);
static_assert(DecodeLumpSumPayment(4000, kLumpSumPayment, true).demand_gold == 4000);
static_assert(DecodeLumpSumPayment(-4000, kLumpSumPayment, false).demand_gold == 4000);
static_assert(DecodeLumpSumPayment(INT32_MIN, kLumpSumPayment, true).offer_gold == 0);
static_assert(DecodeLumpSumPayment(4000, 2, false).offer_gold == 0);

static_assert(DecodeLumpSumPayment(EncodeLumpSumPayment(4000, 0, true), kLumpSumPayment, true).offer_gold == 4000);
static_assert(DecodeLumpSumPayment(EncodeLumpSumPayment(4000, 0, false), kLumpSumPayment, false).offer_gold == 4000);
static_assert(DecodeLumpSumPayment(EncodeLumpSumPayment(0, 4000, true), kLumpSumPayment, true).demand_gold == 4000);
static_assert(DecodeLumpSumPayment(EncodeLumpSumPayment(0, 4000, false), kLumpSumPayment, false).demand_gold == 4000);

PaymentTerms ReadLumpSumPayment(void* action, void* negotiation, bool proposer_is_a) {
    __try {
        const auto* bytes = static_cast<const uint8_t*>(action);
        const uintptr_t vtable = *reinterpret_cast<const uintptr_t*>(bytes);
        if ((vtable != g_state.base + RVA_PaymentAction_Vtable &&
             vtable != g_state.base + RVA_StateGiftAction_Vtable) ||
            *reinterpret_cast<void* const*>(bytes + OFF_PaymentAction_Negotiation) != negotiation) {
            return {};
        }
        const int32_t signed_gold = *reinterpret_cast<const int32_t*>(bytes + OFF_PaymentAction_SignedGold);
        const int32_t mode = *reinterpret_cast<const int32_t*>(bytes + OFF_PaymentAction_Mode);
        return DecodeLumpSumPayment(signed_gold, mode, proposer_is_a);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return {};
    }
}

struct DiplomacyHookState {
    CRITICAL_SECTION cs;
    bool cs_init;
    bool installed;
    volatile long active;
    volatile long in_propose_deal;
    int32_t pending_offer_gold;
    int32_t pending_demand_gold;
    uintptr_t trampoline_addr;
    uint32_t human_wait_ms;
    uint32_t seq;
    char watched_factions[4096];
    char rpc_dir[1024];
    CapturedDeal queue[kMaxIncomingOffers];
    size_t queue_head;
    size_t queue_count;
};

DiplomacyHookState g_dip = {};

bool IsWatchedFactionCsv(const char* csv, const char* key) {
    if (!csv || !csv[0] || !key || !key[0]) return false;
    const size_t klen = std::strlen(key);
    const char* p = csv;
    while (*p) {
        while (*p == ',' || *p == ' ' || *p == '\t') ++p;
        if (!*p) break;
        const char* comma = std::strchr(p, ',');
        const char* end = comma ? comma : (p + std::strlen(p));
        while (end > p && (end[-1] == ' ' || end[-1] == '\t')) --end;
        if (static_cast<size_t>(end - p) == klen && std::strncmp(p, key, klen) == 0) {
            return true;
        }
        p = comma ? (comma + 1) : end;
    }
    return false;
}

const char* GetFactionKeyRaw(const void* faction) {
    if (!IsAlignedPtr(faction)) return nullptr;
    const void* record = *reinterpret_cast<void* const*>(
        static_cast<const uint8_t*>(faction) + OFF_Faction_Record);
    if (!IsAlignedPtr(record)) return nullptr;
    const auto* ts = reinterpret_cast<const TwTempString*>(record);
    const uint32_t len = ts->words[0];
    const char* data = reinterpret_cast<const char*>(static_cast<uintptr_t>(ts->words[2]));
    if (len == 0 || len > 128 || !IsCanonicalPtr(data)) return nullptr;
    return data;
}

bool DipActionInDealRaw(void* action) {
    if (!IsAlignedPtr(action)) return false;
    uintptr_t* vtbl = *reinterpret_cast<uintptr_t**>(action);
    if (!IsAlignedPtr(vtbl)) return false;
    const auto fn = reinterpret_cast<fn_DipAction_InDeal>(vtbl[OFF_DipAction_Vtbl_InDeal / 4]);
    if (!IsCanonicalPtr(reinterpret_cast<void*>(fn))) return false;
    return fn(action);
}

const char* DipTypeName(int32_t t) {
    switch (t) {
        case 0:  return "trade_agreement";
        case 1:  return "cancel_trade";
        case 4:  return "military_alliance";
        case 5:  return "cancel_alliance";
        case 6:  return "trade_regions";
        case 7:  return "technology";
        case 8:  return "state_gift";
        case 9:  return "payments";
        case 10: return "make_vassal";
        case 12: return "peace";
        case 13: return "declare_war";
        case 14: return "join_war";
        case 15: return "break_trade";
        case 16: return "break_military_alliance";
        case 17: return "hostages";
        case 18: return "marriage";
        case 19: return "non_aggression_pact";
        case 20: return "cancel_non_aggression_pact";
        case 21: return "military_access";
        case 22: return "cancel_military_access";
        case 23: return "defensive_alliance";
        case 25: return "make_tributary";
        case 27: return "form_confederation";
        case 28: return "break_non_aggression_pact";
        case 29: return "break_military_access";
        case 30: return "break_defensive_alliance";
        case 31: return "break_vassal";
        case 32: return "break_client_state";
        case 33: return "state_gift_unilateral";
        default: return nullptr;
    }
}

int32_t ParseDipTypeToken(const char* tok, size_t len) {
    while (len > 0 && std::isspace(static_cast<unsigned char>(*tok))) {
        ++tok;
        --len;
    }
    while (len > 0 && std::isspace(static_cast<unsigned char>(tok[len - 1]))) {
        --len;
    }
    if (len == 0) return -1;

    char buf[48] = {};
    if (len >= sizeof(buf)) return -1;
    for (size_t i = 0; i < len; ++i) {
        buf[i] = static_cast<char>(std::tolower(static_cast<unsigned char>(tok[i])));
    }
    buf[len] = '\0';

    bool all_digits = true;
    for (size_t i = 0; i < len; ++i) {
        if (!std::isdigit(static_cast<unsigned char>(buf[i]))) {
            all_digits = false;
            break;
        }
    }
    if (all_digits) {
        return std::atoi(buf);
    }

    if (std::strcmp(buf, "trade") == 0 || std::strcmp(buf, "trade_agreement") == 0) return 0;
    if (std::strcmp(buf, "cancel_trade") == 0) return 1;
    if (std::strcmp(buf, "military_alliance") == 0) return 4;
    if (std::strcmp(buf, "cancel_alliance") == 0) return 5;
    if (std::strcmp(buf, "payments") == 0 || std::strcmp(buf, "gold") == 0) return 9;
    if (std::strcmp(buf, "vassal") == 0 || std::strcmp(buf, "make_vassal") == 0) return 10;
    if (std::strcmp(buf, "peace") == 0 || std::strcmp(buf, "peace_treaty") == 0) return 12;
    if (std::strcmp(buf, "break_trade") == 0) return 15;
    if (std::strcmp(buf, "break_military_alliance") == 0) return 16;
    if (std::strcmp(buf, "nap") == 0 || std::strcmp(buf, "non_aggression_pact") == 0 ||
        std::strcmp(buf, "non_aggression") == 0) return 19;
    if (std::strcmp(buf, "military_access") == 0) return 21;
    if (std::strcmp(buf, "cancel_military_access") == 0) return 22;
    if (std::strcmp(buf, "defensive_alliance") == 0) return 23;
    if (std::strcmp(buf, "make_tributary") == 0 || std::strcmp(buf, "tributary") == 0 ||
        std::strcmp(buf, "client_state") == 0) return 25;
    if (std::strcmp(buf, "break_non_aggression_pact") == 0) return 28;
    if (std::strcmp(buf, "break_military_access") == 0) return 29;
    if (std::strcmp(buf, "break_defensive_alliance") == 0) return 30;
    if (std::strcmp(buf, "break_vassal") == 0) return 31;
    if (std::strcmp(buf, "break_client_state") == 0) return 32;
    return -1;
}

void* FindNegAction(void* neg, int32_t target_type, int32_t prefer_side) {
    const uint32_t count = *reinterpret_cast<const uint32_t*>(
        static_cast<const uint8_t*>(neg) + OFF_Neg_ActionCount);
    void** actions = *reinterpret_cast<void***>(
        static_cast<uint8_t*>(neg) + OFF_Neg_Actions);
    if (!IsAlignedPtr(actions) || count == 0 || count > 64) return nullptr;

    void* fallback = nullptr;
    for (uint32_t i = 0; i < count; ++i) {
        void* act = actions[i];
        if (!IsAlignedPtr(act)) continue;
        const int32_t atype = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(act) + OFF_DipAction_Type);
        if (atype != target_type) continue;
        const int32_t aside = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(act) + OFF_DipAction_Side);
        if (prefer_side < 0 || aside == prefer_side) {
            return act;
        }
        if (!fallback) fallback = act;
    }
    return fallback;
}

void SehCloseNegotiationSafe(uintptr_t base, void* world) {
    __try {
        const auto neg_close = reinterpret_cast<fn_NegClose>(base + RVA_NegClose);
        neg_close(world);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
}

int SehProbeNegotiation(uintptr_t base, void* world, void* fac_a, void* fac_b,
                        char* out, size_t out_cap) {
    bool created_temp = false;
    __try {
        void* existing = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(world) + OFF_World_Negotiation);
        void* neg = existing;
        if (!IsAlignedPtr(neg)) {
            const auto allowed = reinterpret_cast<fn_NegotiateAllowed>(base + RVA_NegotiateAllowed);
            const bool is_allowed = allowed(fac_a, fac_b);
            const auto make_neg = reinterpret_cast<fn_MakeNegotiation>(base + RVA_MakeNegotiation);
            neg = make_neg(world, fac_a, fac_b, 1);
            if (!IsAlignedPtr(neg)) {
                std::snprintf(out, out_cap, "MakeNegotiation returned null (allowed=%d)", is_allowed ? 1 : 0);
                return 0;
            }
            created_temp = true;
        }

        const uint32_t count = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(neg) + OFF_Neg_ActionCount);
        void** actions = *reinterpret_cast<void***>(
            static_cast<uint8_t*>(neg) + OFF_Neg_Actions);
        size_t pos = 0;
        pos += static_cast<size_t>(std::snprintf(
            out + pos, out_cap - pos, "neg=0x%08X temp=%d count=%u actions=[",
            static_cast<unsigned>(reinterpret_cast<uintptr_t>(neg)),
            created_temp ? 1 : 0, count));
        if (IsAlignedPtr(actions)) {
            const uint32_t n = count > 32 ? 32 : count;
            for (uint32_t i = 0; i < n && pos + 48 < out_cap; ++i) {
                void* act = actions[i];
                if (!IsAlignedPtr(act)) continue;
                const uint8_t* ab = static_cast<const uint8_t*>(act);
                const int32_t atype = *reinterpret_cast<const int32_t*>(ab + OFF_DipAction_Type);
                const int32_t aside = *reinterpret_cast<const int32_t*>(ab + OFF_DipAction_Side);
                const uint8_t avail = ab[OFF_DipAction_Available];
                const uint8_t blk = ab[OFF_DipAction_Blocked];
                const bool ind = DipActionInDealRaw(act);
                pos += static_cast<size_t>(std::snprintf(
                    out + pos, out_cap - pos, "%s%u:t%d:s%d:a%u:b%u:d%u",
                    i == 0 ? "" : ",", i, atype, aside, avail, blk, ind ? 1u : 0u));
            }
        }
        if (pos + 2 < out_cap) {
            out[pos++] = ']';
            out[pos] = '\0';
        }
        if (created_temp) {
            const auto neg_close = reinterpret_cast<fn_NegClose>(base + RVA_NegClose);
            neg_close(world);
            created_temp = false;
        }
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        if (created_temp) {
            SehCloseNegotiationSafe(base, world);
        }
        std::snprintf(out, out_cap, "SEH exception 0x%08lX during probe_negotiation", GetExceptionCode());
        return 0;
    }
}

const uint8_t* TreatyMgrFindReadOnly(const void* mgr, const void* fac_b) {
    if (!IsAlignedPtr(mgr) || !IsAlignedPtr(fac_b)) return nullptr;
    const uint32_t target_id =
        *reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(fac_b) + 4);
    const uint8_t* hmap = static_cast<const uint8_t*>(mgr) + 4;
    const uint32_t bucket_count = *reinterpret_cast<const uint32_t*>(hmap + 8);
    const uint8_t* buckets = *reinterpret_cast<const uint8_t* const*>(hmap + 12);
    if (bucket_count == 0 || bucket_count > 65536 || !IsAlignedPtr(buckets)) return nullptr;

    const uint32_t idx = (target_id ^ 0x4A545EEDu) % bucket_count;
    const uint8_t* bucket = buckets + static_cast<size_t>(idx) * 12;
    const uint8_t* sentinel = bucket + 4;
    const uint8_t* node = *reinterpret_cast<const uint8_t* const*>(bucket);
    for (int step = 0; step < 64 && IsAlignedPtr(node) && node != sentinel; ++step) {
        const uint32_t key = *reinterpret_cast<const uint32_t*>(node + 8);
        if (key == target_id) {
            return node + 0x0C;
        }
        node = *reinterpret_cast<const uint8_t* const*>(node + 4);
    }
    return nullptr;
}

int SehQueryTreaty(uintptr_t base, void* fac_a, void* fac_b, void* world, char* out, size_t out_cap) {
    if (!IsAlignedPtr(fac_a) || !IsAlignedPtr(fac_b)) {
        std::snprintf(out, out_cap, "invalid faction pointer");
        return 0;
    }
    __try {
        int trade = 0;
        int nap = 0;
        int war = 0;
        int def_ally = 0;
        int mil_ally = 0;
        int32_t mil_access = 0;
        int is_vassal = 0;
        int target_vassal = 0;

        void* mgr = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(fac_a) + OFF_Faction_TreatyMgr);
        const uint8_t* eb = TreatyMgrFindReadOnly(mgr, fac_b);
        if (IsAlignedPtr(eb)) {
            trade = eb[OFF_TreatyEntry_Trade] != 0 ? 1 : 0;
            nap = eb[OFF_TreatyEntry_NAP] != 0 ? 1 : 0;
            mil_access = *reinterpret_cast<const int32_t*>(eb + OFF_TreatyEntry_MilAccess);
            void* rel = *reinterpret_cast<void* const*>(eb + OFF_TreatyEntry_RelObj);
            if (IsAlignedPtr(rel)) {
                const int32_t rel_state = *reinterpret_cast<const int32_t*>(
                    static_cast<const uint8_t*>(rel) + OFF_TreatyRel_State);
                if (rel_state == 0) war = 1;
                else if (rel_state == 2) def_ally = 1;
                else if (rel_state == 3) mil_ally = 1;
            }
        }
        void* a_overlord = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(fac_a) + OFF_Faction_Overlord);
        void* b_overlord = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(fac_b) + OFF_Faction_Overlord);
        if (a_overlord == fac_b) is_vassal = 1;
        if (b_overlord == fac_a) target_vassal = 1;

        if (IsAlignedPtr(world)) {
            int can_trade_val = 0;
            if (!war && !trade) {
                void* trade_mgr = *reinterpret_cast<void**>(
                    static_cast<uint8_t*>(world) + OFF_World_TradeMgr);
                if (IsAlignedPtr(trade_mgr)) {
                    const auto can_route = reinterpret_cast<fn_TradeMgr_CanEstablishRoute>(
                        base + RVA_TradeMgr_CanEstablishRoute);
                    if (can_route(trade_mgr, fac_a, fac_b) != 0 && can_route(trade_mgr, fac_b, fac_a) != 0) {
                        can_trade_val = 1;
                    }
                }
            }
            std::snprintf(
                out, out_cap,
                "war=%d;nap=%d;trade=%d;def_ally=%d;mil_ally=%d;mil_access=%d;is_vassal=%d;target_vassal=%d;can_trade=%d",
                war, nap, trade, def_ally, mil_ally, static_cast<int>(mil_access), is_vassal, target_vassal, can_trade_val);
            return 1;
        }

        std::snprintf(
            out, out_cap,
            "war=%d;nap=%d;trade=%d;def_ally=%d;mil_ally=%d;mil_access=%d;is_vassal=%d;target_vassal=%d",
            war, nap, trade, def_ally, mil_ally, static_cast<int>(mil_access), is_vassal, target_vassal);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(out, out_cap, "SEH exception 0x%08lX during query_treaty", GetExceptionCode());
        return 0;
    }
}

size_t AppendJsonKeyList(char* out, size_t cap, size_t pos, const char* field,
                          const char* keys[], size_t count, bool leading_comma) {
    if (pos + 48 >= cap) return pos;
    pos += static_cast<size_t>(std::snprintf(out + pos, cap - pos, "%s\"%s\":[", leading_comma ? "," : "", field));
    for (size_t i = 0; i < count && pos + 80 < cap; ++i) {
        pos += static_cast<size_t>(std::snprintf(out + pos, cap - pos, "%s\"%s\"", i == 0 ? "" : ",", keys[i]));
    }
    if (pos + 2 < cap) out[pos++] = ']';
    out[pos] = '\0';
    return pos;
}

int SehQueryAllTreaties(uintptr_t base, void* fac_a, char* out, size_t out_cap) {
    if (!IsAlignedPtr(fac_a)) {
        std::snprintf(out, out_cap, "invalid faction pointer");
        return 0;
    }
    __try {
        const char* naps[64] = {};
        const char* trades[64] = {};
        const char* def_allies[64] = {};
        const char* mil_allies[64] = {};
        const char* mil_access[64] = {};
        const char* vassals[64] = {};
        const char* overlords[8] = {};
        const char* can_trade[128] = {};
        size_t n_nap = 0, n_trd = 0, n_da = 0, n_ma = 0, n_acc = 0, n_vas = 0, n_ov = 0, n_ct = 0;

        void* trade_mgr = nullptr;
        void* env_ptr = *reinterpret_cast<void**>(static_cast<uint8_t*>(fac_a) + 0x158);
        if (IsAlignedPtr(env_ptr)) {
            void* world_ptr = *reinterpret_cast<void**>(static_cast<uint8_t*>(env_ptr) + OFF_CampaignEnv_World);
            if (IsAlignedPtr(world_ptr)) {
                void* tm = *reinterpret_cast<void**>(static_cast<uint8_t*>(world_ptr) + OFF_World_TradeMgr);
                if (IsAlignedPtr(tm)) trade_mgr = tm;
            }
        }
        const auto can_route = reinterpret_cast<fn_TradeMgr_CanEstablishRoute>(
            base + RVA_TradeMgr_CanEstablishRoute);

        void* a_ov = *reinterpret_cast<void**>(static_cast<uint8_t*>(fac_a) + OFF_Faction_Overlord);
        if (IsAlignedPtr(a_ov)) {
            const char* ok_key = GetFactionKeyRaw(a_ov);
            if (ok_key) overlords[n_ov++] = ok_key;
        }

        void* mgr = *reinterpret_cast<void**>(static_cast<uint8_t*>(fac_a) + OFF_Faction_TreatyMgr);
        if (IsAlignedPtr(mgr)) {
            const uint8_t* hmap = static_cast<const uint8_t*>(mgr) + 4;
            const uint32_t bucket_count = *reinterpret_cast<const uint32_t*>(hmap + 8);
            const uint8_t* buckets = *reinterpret_cast<const uint8_t* const*>(hmap + 12);
            if (bucket_count > 0 && bucket_count <= 4096 && IsAlignedPtr(buckets)) {
                for (uint32_t bi = 0; bi < bucket_count; ++bi) {
                    const uint8_t* bucket = buckets + static_cast<size_t>(bi) * 12;
                    const uint8_t* sentinel = bucket + 4;
                    const uint8_t* node = *reinterpret_cast<const uint8_t* const*>(bucket);
                    for (int step = 0; step < 32 && IsAlignedPtr(node) && node != sentinel; ++step) {
                        const uint8_t* eb = node + 0x0C;
                        const void* fac_b = *reinterpret_cast<void* const*>(eb + 4);
                        const char* okey = (IsAlignedPtr(fac_b) && fac_b != fac_a) ? GetFactionKeyRaw(fac_b) : nullptr;
                        if (okey && std::strcmp(okey, "rebels") != 0) {
                            const bool is_trd = eb[OFF_TreatyEntry_Trade] != 0;
                            if (eb[OFF_TreatyEntry_NAP] != 0 && n_nap < 64) naps[n_nap++] = okey;
                            if (is_trd && n_trd < 64) trades[n_trd++] = okey;
                            const int32_t acc = *reinterpret_cast<const int32_t*>(eb + OFF_TreatyEntry_MilAccess);
                            if (acc != 0 && n_acc < 64) mil_access[n_acc++] = okey;
                            bool is_war = false;
                            void* rel = *reinterpret_cast<void* const*>(eb + OFF_TreatyEntry_RelObj);
                            if (IsAlignedPtr(rel)) {
                                const int32_t rs = *reinterpret_cast<const int32_t*>(
                                    static_cast<const uint8_t*>(rel) + OFF_TreatyRel_State);
                                if (rs == 0) is_war = true;
                                else if (rs == 2 && n_da < 64) def_allies[n_da++] = okey;
                                else if (rs == 3 && n_ma < 64) mil_allies[n_ma++] = okey;
                            }
                            void* b_ov = *reinterpret_cast<void* const*>(
                                static_cast<const uint8_t*>(fac_b) + OFF_Faction_Overlord);
                            if (b_ov == fac_a && n_vas < 64) vassals[n_vas++] = okey;
                            if (trade_mgr && !is_war && !is_trd && n_ct < 128) {
                                void* fb_mut = const_cast<void*>(fac_b);
                                if (can_route(trade_mgr, fac_a, fb_mut) != 0 &&
                                    can_route(trade_mgr, fb_mut, fac_a) != 0) {
                                    can_trade[n_ct++] = okey;
                                }
                            }
                        }
                        node = *reinterpret_cast<const uint8_t* const*>(node + 4);
                    }
                }
            }
        }

        size_t pos = 0;
        if (pos + 2 < out_cap) out[pos++] = '{';
        pos = AppendJsonKeyList(out, out_cap, pos, "non_aggression_pacts_with", naps, n_nap, false);
        pos = AppendJsonKeyList(out, out_cap, pos, "trading_with", trades, n_trd, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "defensive_allies_with", def_allies, n_da, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "military_allies_with", mil_allies, n_ma, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "military_access_with", mil_access, n_acc, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "vassals", vassals, n_vas, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "vassal_of", overlords, n_ov, true);
        pos = AppendJsonKeyList(out, out_cap, pos, "can_trade", can_trade, n_ct, true);
        if (pos + 2 < out_cap) out[pos++] = '}';
        out[pos] = '\0';
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(out, out_cap, "SEH exception 0x%08lX during query_all_treaties", GetExceptionCode());
        return 0;
    }
}

int SehProposeDeal(uintptr_t base, void* world, void* fac_a, void* fac_b,
                   const char* action_spec, int32_t offer_gold, int32_t demand_gold,
                   char* msg_out, size_t msg_cap) {
    if (!IsAlignedPtr(world) || !IsAlignedPtr(fac_a) || !IsAlignedPtr(fac_b)) {
        std::snprintf(msg_out, msg_cap, "invalid world or faction pointer");
        return 0;
    }
    int32_t req_types[kMaxDealActions] = {};
    size_t req_count = 0;
    if (action_spec && action_spec[0]) {
        const char* p = action_spec;
        while (*p && req_count < kMaxDealActions) {
            const char* comma = std::strchr(p, ',');
            const size_t tlen = comma ? static_cast<size_t>(comma - p) : std::strlen(p);
            const int32_t t = ParseDipTypeToken(p, tlen);
            if (t < 0) {
                std::snprintf(msg_out, msg_cap, "unknown diplomatic action token in '%s'", action_spec);
                return 0;
            }
            req_types[req_count++] = t;
            if (!comma) break;
            p = comma + 1;
        }
    }
    if (offer_gold > 0 || demand_gold > 0) {
        bool has_pay = false;
        for (size_t i = 0; i < req_count; ++i) {
            if (req_types[i] == 9) { has_pay = true; break; }
        }
        if (!has_pay && req_count < kMaxDealActions) {
            req_types[req_count++] = 9;
        }
    }
    if (req_count == 0) {
        std::snprintf(msg_out, msg_cap, "propose_deal requires at least one diplomatic action or gold amount");
        return 0;
    }

    // Add gold last: a payment that is alone in the deal is turned into a state gift by the engine.
    for (size_t i = 0; i + 1 < req_count; ++i) {
        if (req_types[i] == kDipActionPayments) {
            const int32_t next = req_types[i + 1];
            req_types[i + 1] = req_types[i];
            req_types[i] = next;
        }
    }

    volatile int stage = 0;
    volatile bool created_neg = false;
    __try {
        stage = 1;
        void* existing = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(world) + OFF_World_Negotiation);
        if (IsAlignedPtr(existing)) {
            std::snprintf(msg_out, msg_cap, "another negotiation is already active in world");
            return 0;
        }

        stage = 2;
        const auto make_neg = reinterpret_cast<fn_MakeNegotiation>(base + RVA_MakeNegotiation);
        void* neg = make_neg(world, fac_a, fac_b, 1);
        if (!IsAlignedPtr(neg)) {
            std::snprintf(msg_out, msg_cap, "MakeNegotiation failed");
            return 0;
        }
        created_neg = true;

        stage = 3;
        alignas(16) uint8_t terms[0x180] = {};
        const auto terms_ctor = reinterpret_cast<fn_DealTerms_ctor>(base + RVA_DealTerms_ctor);
        const auto terms_dtor = reinterpret_cast<fn_DealTerms_dtor>(base + RVA_DealTerms_dtor);
        const auto apply_terms = reinterpret_cast<fn_Action_ApplyTerms>(base + RVA_Action_ApplyTerms);
        const auto neg_close = reinterpret_cast<fn_NegClose>(base + RVA_NegClose);

        terms_ctor(terms);
        for (size_t i = 0; i < req_count; ++i) {
            if (req_types[i] == kDipActionMilitaryAccess) {
                *reinterpret_cast<int32_t*>(terms + OFF_DealTerms_AccessTurnsOneWay) = -1;
                *reinterpret_cast<int32_t*>(terms + OFF_DealTerms_AccessTurnsOtherWay) = -1;
            } else if (req_types[i] == kDipActionMakeTributary) {
                // The target always becomes the proposer's tributary, never the other way round.
                const bool proposer_is_a =
                    fac_a == *reinterpret_cast<void* const*>(static_cast<const uint8_t*>(neg) + OFF_Neg_FactionA);
                terms[proposer_is_a ? OFF_DealTerms_BTributaryOfA : OFF_DealTerms_ATributaryOfB] = 1;
            }
        }
        stage = 4;
        if (offer_gold > 0 || demand_gold > 0) {
            const auto* neg_bytes = static_cast<const uint8_t*>(neg);
            const void* first = *reinterpret_cast<void* const*>(neg_bytes + OFF_Neg_FactionA);
            const void* second = *reinterpret_cast<void* const*>(neg_bytes + OFF_Neg_FactionB);
            if (!((fac_a == first && fac_b == second) || (fac_a == second && fac_b == first))) {
                terms_dtor(terms);
                neg_close(world);
                std::snprintf(msg_out, msg_cap, "could not verify the factions for the requested payment");
                return 0;
            }
            const int32_t payment = EncodeLumpSumPayment(offer_gold, demand_gold, fac_a == first);
            const auto setter_rva = payment < 0 ? RVA_DealTerms_SetNegativeGold : RVA_DealTerms_SetPositiveGold;
            const auto set_gold = reinterpret_cast<fn_DealTerms_SetGold>(base + setter_rva);
            set_gold(terms, payment < 0 ? -payment : payment);
        }

        stage = 5;
        size_t added = 0;
        int32_t fail_type = -1;
        uint8_t fail_avail = 0;
        uint8_t fail_blk = 0;
        for (size_t i = 0; i < req_count; ++i) {
            void* act = FindNegAction(neg, req_types[i], 1);
            if (!IsAlignedPtr(act)) {
                fail_type = req_types[i];
                break;
            }
            const uint8_t avail = static_cast<const uint8_t*>(act)[OFF_DipAction_Available];
            const uint8_t blk = static_cast<const uint8_t*>(act)[OFF_DipAction_Blocked];
            if (avail == 0 || blk != 0) {
                fail_type = req_types[i];
                fail_avail = avail;
                fail_blk = blk;
                break;
            }
            apply_terms(act, terms);
            // Gold on its own: the engine clears the payment and puts the same amount in a state gift.
            const bool as_gift = req_types[i] == kDipActionPayments && req_count == 1 &&
                DipActionInDealRaw(FindNegAction(neg, kDipActionStateGift, 1));
            if (as_gift || DipActionInDealRaw(act)) {
                ++added;
            } else {
                fail_type = req_types[i];
                fail_avail = avail;
                fail_blk = blk;
                break;
            }
        }
        stage = 6;
        terms_dtor(terms);

        if (added != req_count) {
            neg_close(world);
            std::snprintf(msg_out, msg_cap,
                          "diplomatic action type=%d unavailable or blocked (avail=%u blocked=%u added=%u/%u)",
                          fail_type, fail_avail, fail_blk,
                          static_cast<unsigned>(added), static_cast<unsigned>(req_count));
            return 0;
        }

        stage = 7;
        const bool target_is_human =
            static_cast<const uint8_t*>(fac_b)[OFF_Faction_IsHuman] != 0;
        g_dip.pending_offer_gold = offer_gold;
        g_dip.pending_demand_gold = demand_gold;
        const auto dispatch = reinterpret_cast<fn_DispatchNeg>(base + RVA_DispatchNeg);
        dispatch(neg, 0);
        g_dip.pending_offer_gold = 0;
        g_dip.pending_demand_gold = 0;

        stage = 8;
        if (target_is_human) {
            std::snprintf(msg_out, msg_cap, "dispatched_to_human actions=%s", action_spec ? action_spec : "");
            return 1;
        }

        // For AI targets, DispatchNeg invokes CAI_RespondToNeg synchronously.
        const int32_t outcome = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(neg) + OFF_Neg_Outcome);
        void* leftover = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(world) + OFF_World_Negotiation);
        if (IsAlignedPtr(leftover)) {
            neg_close(world);
        }
        const bool accepted = (outcome != 2);
        std::snprintf(msg_out, msg_cap, "ai_evaluated outcome=%d accepted=%s actions=%s",
                      outcome, accepted ? "true" : "false", action_spec ? action_spec : "");
        return accepted ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        if (created_neg) {
            __try {
                void* leftover = *reinterpret_cast<void**>(
                    static_cast<uint8_t*>(world) + OFF_World_Negotiation);
                if (IsAlignedPtr(leftover)) {
                    const auto neg_close = reinterpret_cast<fn_NegClose>(base + RVA_NegClose);
                    neg_close(world);
                }
            } __except (EXCEPTION_EXECUTE_HANDLER) {
            }
        }
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during propose_deal stage=%d",
                      GetExceptionCode(), stage);
        return 0;
    }
}

bool WriteBytesFileAtomicUtf8(const char* dst_utf8, const void* data, DWORD len, DWORD* last_err_out = nullptr) {
    wchar_t dst_w[1024] = {};
    if (!Utf8OrAcpToWide(dst_utf8, dst_w, 1024)) {
        if (last_err_out) *last_err_out = ERROR_INVALID_NAME;
        return false;
    }
    wchar_t tmp_w[1040] = {};
    if (_snwprintf(tmp_w, 1040, L"%s.tmp", dst_w) <= 0) {
        if (last_err_out) *last_err_out = ERROR_FILENAME_EXCED_RANGE;
        return false;
    }
    tmp_w[1039] = L'\0';
    HANDLE hf = CreateFileW(tmp_w, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                            nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (hf == INVALID_HANDLE_VALUE) {
        if (last_err_out) *last_err_out = GetLastError();
        return false;
    }
    DWORD total = 0;
    const uint8_t* ptr = static_cast<const uint8_t*>(data);
    BOOL ok = TRUE;
    while (total < len) {
        DWORD chunk = 0;
        if (!WriteFile(hf, ptr + total, len - total, &chunk, nullptr) || chunk == 0) {
            ok = FALSE;
            break;
        }
        total += chunk;
    }
    CloseHandle(hf);
    if (!ok) {
        if (last_err_out) *last_err_out = GetLastError();
        DeleteFileW(tmp_w);
        return false;
    }
    if (!MoveFileReplaceWithRetryW(tmp_w, dst_w, MOVEFILE_REPLACE_EXISTING)) {
        if (last_err_out) *last_err_out = GetLastError();
        DeleteFileW(tmp_w);
        return false;
    }
    return true;
}

bool WriteTextFileAtomic(const char* dir_path, const char* filename, const char* content) {
    char dst_path[1024] = {};
    std::snprintf(dst_path, sizeof(dst_path), "%s\\%s", dir_path, filename);
    return WriteBytesFileAtomicUtf8(dst_path, content, static_cast<DWORD>(std::strlen(content)));
}

static const char* kDipRpcPipeName = "\\\\.\\pipe\\tw_attila_dip_rpc";

static bool ParseRpcAcceptJson(const char* buf, const char* req_id, bool* accept_out) {
    if (!buf || !req_id || !accept_out) return false;
    if (std::strstr(buf, req_id) == nullptr) return false;
    const char* acc = std::strstr(buf, "\"accept\"");
    if (!acc) return false;
    const char* colon = std::strchr(acc + 8, ':');
    if (!colon) return false;
    ++colon;
    while (*colon && std::isspace(static_cast<unsigned char>(*colon))) ++colon;
    if (std::strncmp(colon, "true", 4) == 0) {
        *accept_out = true;
        return true;
    }
    if (std::strncmp(colon, "false", 5) == 0) {
        *accept_out = false;
        return true;
    }
    return false;
}

static bool TryNamedPipeRpcDiplomacy(const char* pipe_name, const char* req_json, const char* req_id,
                                     uint32_t timeout_ms, bool* accept_out, bool* pipe_connected_out) {
    if (pipe_connected_out) *pipe_connected_out = false;
    if (!pipe_name || !pipe_name[0] || !req_json || !req_id || !accept_out) return false;
    HANDLE hPipe = CreateFileA(pipe_name, GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                               OPEN_EXISTING, 0, nullptr);
    if (hPipe == INVALID_HANDLE_VALUE && GetLastError() == ERROR_PIPE_BUSY) {
        if (WaitNamedPipeA(pipe_name, 250)) {
            hPipe = CreateFileA(pipe_name, GENERIC_READ | GENERIC_WRITE, 0, nullptr,
                                OPEN_EXISTING, 0, nullptr);
        }
    }
    if (hPipe == INVALID_HANDLE_VALUE) {
        return false;
    }

    char line_buf[800] = {};
    const int line_len = std::snprintf(line_buf, sizeof(line_buf), "%s\n", req_json);
    if (line_len <= 0 || static_cast<size_t>(line_len) >= sizeof(line_buf)) {
        CloseHandle(hPipe);
        return false;
    }
    DWORD written = 0;
    if (!WriteFile(hPipe, line_buf, static_cast<DWORD>(line_len), &written, nullptr) ||
        written != static_cast<DWORD>(line_len)) {
        CloseHandle(hPipe);
        return false;
    }
    if (pipe_connected_out) *pipe_connected_out = true;

    char resp_buf[4096] = {};
    size_t resp_used = 0;
    const DWORD start = GetTickCount();
    while (static_cast<uint32_t>(GetTickCount() - start) < timeout_ms) {
        DWORD avail = 0;
        if (!PeekNamedPipe(hPipe, nullptr, 0, nullptr, &avail, nullptr)) {
            break;
        }
        if (avail > 0) {
            const size_t cap_left = sizeof(resp_buf) - 1 - resp_used;
            if (cap_left == 0) break;
            const DWORD to_read = avail < static_cast<DWORD>(cap_left) ? avail : static_cast<DWORD>(cap_left);
            DWORD rd = 0;
            if (!ReadFile(hPipe, resp_buf + resp_used, to_read, &rd, nullptr) || rd == 0) {
                break;
            }
            resp_used += rd;
            resp_buf[resp_used] = '\0';
            if (ParseRpcAcceptJson(resp_buf, req_id, accept_out)) {
                CloseHandle(hPipe);
                return true;
            }
            if (std::strchr(resp_buf, '\n') != nullptr) {
                break;
            }
        } else {
            Sleep(2);
        }
    }
    CloseHandle(hPipe);
    return false;
}

bool PollRpcDiplomacyDecision(const char* rpc_dir, const char* req_id, uint32_t timeout_ms, bool* accept_out) {
    char resp_path[1024] = {};
    std::snprintf(resp_path, sizeof(resp_path), "%s\\diplomacy_response.json", rpc_dir);
    wchar_t resp_w[1024] = {};
    if (!Utf8OrAcpToWide(resp_path, resp_w, 1024)) return false;
    const DWORD start = GetTickCount();
    while (static_cast<uint32_t>(GetTickCount() - start) < timeout_ms) {
        HANDLE hf = CreateFileW(resp_w, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (hf != INVALID_HANDLE_VALUE) {
            char buf[4096] = {};
            DWORD rd = 0;
            const BOOL ok = ReadFile(hf, buf, sizeof(buf) - 1, &rd, nullptr);
            CloseHandle(hf);
            if (ok && rd > 0) {
                buf[rd] = '\0';
                if (ParseRpcAcceptJson(buf, req_id, accept_out)) {
                    DeleteFileW(resp_w);
                    return true;
                }
            }
        }
        Sleep(25);
    }
    return false;
}

void PushCapturedOffer(const CapturedDeal& deal) {
    if (!g_dip.cs_init) return;
    EnterCriticalSection(&g_dip.cs);
    if (g_dip.queue_count < kMaxIncomingOffers) {
        const size_t slot = (g_dip.queue_head + g_dip.queue_count) % kMaxIncomingOffers;
        g_dip.queue[slot] = deal;
        ++g_dip.queue_count;
    }
    LeaveCriticalSection(&g_dip.cs);
}

bool IsRoutinePolicyCsv(const char* csv) {
    if (!csv || !csv[0]) return false;
    const char* p = csv;
    int count = 0;
    while (*p) {
        while (*p == ',' || *p == ' ') ++p;
        if (!*p) break;
        const char* start = p;
        while (*p && *p != ',') ++p;
        const size_t len = static_cast<size_t>(p - start);
        const bool ok =
            (len == 15 && std::strncmp(start, "trade_agreement", 15) == 0) ||
            (len == 19 && std::strncmp(start, "non_aggression_pact", 19) == 0) ||
            (len == 15 && std::strncmp(start, "military_access", 15) == 0);
        if (!ok) return false;
        ++count;
    }
    return count > 0;
}

struct ExtractedNegDeal {
    bool ok;
    bool watched_recipient;
    bool proposer_is_human;
    bool proposer_is_watched_llm;
    bool known_proposer;
    bool proposer_is_a;
    bool multiple_payments;
    void* payment_action;
    CapturedDeal deal;
};

void SehExtractNegDeal(void* neg, const char* watched, ExtractedNegDeal* out) {
    std::memset(out, 0, sizeof(*out));
    __try {
        void* fac_a = *reinterpret_cast<void**>(static_cast<uint8_t*>(neg) + OFF_Neg_FactionA);
        void* fac_b = *reinterpret_cast<void**>(static_cast<uint8_t*>(neg) + OFF_Neg_FactionB);
        void* proposer = *reinterpret_cast<void**>(static_cast<uint8_t*>(neg) + OFF_Neg_Proposer);
        const bool known_proposer = IsAlignedPtr(proposer) && (proposer == fac_a || proposer == fac_b);
        if (!known_proposer) proposer = fac_a;
        void* recipient = (proposer == fac_a) ? fac_b : fac_a;
        if (!IsAlignedPtr(proposer) || !IsAlignedPtr(recipient)) return;

        const char* recip_key = GetFactionKeyRaw(recipient);
        const char* prop_key = GetFactionKeyRaw(proposer);
        if (!recip_key || !prop_key) return;
        out->ok = true;
        if (!IsWatchedFactionCsv(watched, recip_key)) return;
        out->watched_recipient = true;
        out->known_proposer = known_proposer;
        out->proposer_is_a = (proposer == fac_a);
        out->proposer_is_human = static_cast<const uint8_t*>(proposer)[OFF_Faction_IsHuman] != 0;
        out->proposer_is_watched_llm = IsWatchedFactionCsv(watched, prop_key);

        std::snprintf(out->deal.proposer, sizeof(out->deal.proposer), "%s", prop_key);
        std::snprintf(out->deal.recipient, sizeof(out->deal.recipient), "%s", recip_key);
        const uint32_t count = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(neg) + OFF_Neg_ActionCount);
        void** actions = *reinterpret_cast<void***>(
            static_cast<uint8_t*>(neg) + OFF_Neg_Actions);
        size_t pos = 0;
        if (IsAlignedPtr(actions)) {
            const uint32_t n = count > 32 ? 32 : count;
            for (uint32_t i = 0; i < n; ++i) {
                void* act = actions[i];
                if (!DipActionInDealRaw(act)) continue;
                int32_t atype = *reinterpret_cast<const int32_t*>(
                    static_cast<const uint8_t*>(act) + OFF_DipAction_Type);
                // A gold-only deal arrives as a state gift; report it as the payment it is.
                if (atype == kDipActionStateGift) atype = kDipActionPayments;
                if (atype == kDipActionPayments) {
                    out->multiple_payments |= (out->payment_action != nullptr);
                    out->payment_action = act;
                }
                if (pos + 1 < sizeof(out->deal.types_csv)) {
                    const size_t rem = sizeof(out->deal.types_csv) - pos;
                    const char* tname = DipTypeName(atype);
                    const int wrote = tname
                        ? std::snprintf(out->deal.types_csv + pos, rem, "%s%s", pos == 0 ? "" : ",", tname)
                        : std::snprintf(out->deal.types_csv + pos, rem, "%s%d", pos == 0 ? "" : ",", atype);
                    if (wrote > 0) {
                        const size_t max_add = rem - 1;
                        pos += static_cast<size_t>(wrote) < max_add ? static_cast<size_t>(wrote) : max_add;
                    }
                }
            }
        }
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        out->ok = false;
        out->watched_recipient = false;
    }
}

void __fastcall Hook_CAI_RespondToNeg(void* cai_this, void* /*edx*/, void* neg, int32_t arg) {
    const auto orig = reinterpret_cast<fn_CAI_RespondToNeg>(g_dip.trampoline_addr);
    if (InterlockedCompareExchange(&g_dip.active, 0, 0) == 0 ||
        !IsAlignedPtr(neg)) {
        orig(cai_this, neg, arg);
        return;
    }

    char watched[4096] = {};
    char rpc_dir[1024] = {};
    uint32_t wait_ms = 45000;
    int32_t offer_gold = 0;
    int32_t demand_gold = 0;
    EnterCriticalSection(&g_dip.cs);
    std::snprintf(watched, sizeof(watched), "%s", g_dip.watched_factions);
    std::snprintf(rpc_dir, sizeof(rpc_dir), "%s", g_dip.rpc_dir);
    wait_ms = g_dip.human_wait_ms > 0 ? g_dip.human_wait_ms : 45000;
    offer_gold = g_dip.pending_offer_gold;
    demand_gold = g_dip.pending_demand_gold;
    LeaveCriticalSection(&g_dip.cs);

    if (!watched[0]) {
        orig(cai_this, neg, arg);
        return;
    }

    ExtractedNegDeal info = {};
    SehExtractNegDeal(neg, watched, &info);
    if (!info.ok || !info.watched_recipient) {
        orig(cai_this, neg, arg);
        return;
    }

    const CapturedDeal& deal = info.deal;
    void* payment_action = info.payment_action;
    if (info.proposer_is_human) {
        const auto payment = payment_action && !info.multiple_payments && info.known_proposer
            ? ReadLumpSumPayment(payment_action, neg, info.proposer_is_a)
            : PaymentTerms{};
        offer_gold = payment.offer_gold;
        demand_gold = payment.demand_gold;
    }

    if ((info.proposer_is_human || info.proposer_is_watched_llm) && rpc_dir[0]) {
        const uint32_t seq = static_cast<uint32_t>(
            InterlockedIncrement(reinterpret_cast<volatile long*>(&g_dip.seq)));
        char req_id[64] = {};
        std::snprintf(req_id, sizeof(req_id), "dip-%lu-%u", GetTickCount(), seq);
        char req_json[768] = {};
        std::snprintf(
            req_json, sizeof(req_json),
            "{\"request_id\":\"%s\",\"proposer\":\"%s\",\"recipient\":\"%s\",\"actions\":\"%s\",\"offer_gold\":%d,\"demand_gold\":%d}",
            req_id, deal.proposer, deal.recipient, deal.types_csv, offer_gold, demand_gold);
        bool accept = false;
        bool pipe_connected = false;
        if (TryNamedPipeRpcDiplomacy(kDipRpcPipeName, req_json, req_id, wait_ms, &accept, &pipe_connected)) {
            if (accept) {
                const auto neg_accept = reinterpret_cast<fn_Neg_Accept>(g_state.base + RVA_Neg_Accept);
                neg_accept(neg);
            } else {
                const auto neg_reject = reinterpret_cast<fn_Neg_Reject>(g_state.base + RVA_Neg_Reject);
                neg_reject(neg, arg);
            }
            return;
        }

        if (!pipe_connected) {
            char stale_resp[1024] = {};
            wchar_t stale_resp_w[1024] = {};
            std::snprintf(stale_resp, sizeof(stale_resp), "%s\\diplomacy_response.json", rpc_dir);
            if (Utf8OrAcpToWide(stale_resp, stale_resp_w, 1024)) DeleteFileW(stale_resp_w);

            if (WriteTextFileAtomic(rpc_dir, "diplomacy_request.json", req_json)) {
                const bool decided = PollRpcDiplomacyDecision(rpc_dir, req_id, wait_ms, &accept);
                char req_path[1024] = {};
                wchar_t req_path_w[1024] = {};
                std::snprintf(req_path, sizeof(req_path), "%s\\diplomacy_request.json", rpc_dir);
                if (Utf8OrAcpToWide(req_path, req_path_w, 1024)) DeleteFileW(req_path_w);
                if (decided) {
                    if (accept) {
                        const auto neg_accept = reinterpret_cast<fn_Neg_Accept>(g_state.base + RVA_Neg_Accept);
                        neg_accept(neg);
                    } else {
                        const auto neg_reject = reinterpret_cast<fn_Neg_Reject>(g_state.base + RVA_Neg_Reject);
                        neg_reject(neg, arg);
                    }
                    return;
                }
            }
        }
        // Fallback to native CAI if no external watcher answered in time.
        orig(cai_this, neg, arg);
        return;
    }

    // Fast policy-only Named Pipe check for free routine native AI offers (trade, NAP, military access).
    // Never invokes an LLM or disk RPC; if undecided or pipe unavailable, falls through to PushCapturedOffer.
    if (payment_action == nullptr && IsRoutinePolicyCsv(deal.types_csv) && rpc_dir[0]) {
        const uint32_t seq = static_cast<uint32_t>(
            InterlockedIncrement(reinterpret_cast<volatile long*>(&g_dip.seq)));
        char req_id[64] = {};
        std::snprintf(req_id, sizeof(req_id), "dip-pol-%lu-%u", GetTickCount(), seq);
        char req_json[768] = {};
        std::snprintf(
            req_json, sizeof(req_json),
            "{\"request_id\":\"%s\",\"proposer\":\"%s\",\"recipient\":\"%s\",\"actions\":\"%s\",\"offer_gold\":0,\"demand_gold\":0,\"policy_only\":true}",
            req_id, deal.proposer, deal.recipient, deal.types_csv);
        bool accept = false;
        bool pipe_connected = false;
        if (TryNamedPipeRpcDiplomacy(kDipRpcPipeName, req_json, req_id, 250, &accept, &pipe_connected)) {
            if (accept) {
                const auto neg_accept = reinterpret_cast<fn_Neg_Accept>(g_state.base + RVA_Neg_Accept);
                neg_accept(neg);
            } else {
                const auto neg_reject = reinterpret_cast<fn_Neg_Reject>(g_state.base + RVA_Neg_Reject);
                neg_reject(neg, arg);
            }
            return;
        }
    }

    // AI -> watched LLM faction: capture terms for the next LLM turn and decline native auto-sign.
    PushCapturedOffer(deal);
    const auto neg_reject = reinterpret_cast<fn_Neg_Reject>(g_state.base + RVA_Neg_Reject);
    neg_reject(neg, arg);
}

constexpr uint8_t kCaiRespondExpected10[10] = {
    0x53, 0x8B, 0xD9, 0x56, 0x8B, 0x8B, 0xB0, 0x04, 0x00, 0x00
};

bool InstallCaiRespondHook(char* err_out, size_t err_cap) {
    if (g_dip.installed) return true;
    const uintptr_t target = g_state.base + RVA_CAI_RespondToNeg;
    if (RVA_CAI_RespondToNeg + 10 > g_state.image_size ||
        std::memcmp(reinterpret_cast<const void*>(target), kCaiRespondExpected10, 10) != 0) {
        std::snprintf(err_out, err_cap, "CAI_RespondToNeg 10-byte prologue mismatch");
        return false;
    }

    uint8_t* tramp = static_cast<uint8_t*>(
        VirtualAlloc(nullptr, 32, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE));
    if (!tramp) {
        std::snprintf(err_out, err_cap, "VirtualAlloc failed for diplomacy trampoline");
        return false;
    }
    std::memcpy(tramp, kCaiRespondExpected10, 10);
    tramp[10] = 0xE9;
    const int32_t back_rel = static_cast<int32_t>((target + 10) - reinterpret_cast<uintptr_t>(tramp + 15));
    std::memcpy(tramp + 11, &back_rel, 4);
    FlushInstructionCache(GetCurrentProcess(), tramp, 15);

    DWORD old_prot = 0;
    if (!VirtualProtect(reinterpret_cast<void*>(target), 10, PAGE_EXECUTE_READWRITE, &old_prot)) {
        VirtualFree(tramp, 0, MEM_RELEASE);
        std::snprintf(err_out, err_cap, "VirtualProtect failed on CAI_RespondToNeg");
        return false;
    }
    uint8_t patch[10] = {};
    patch[0] = 0xE9;
    const int32_t jmp_rel = static_cast<int32_t>(reinterpret_cast<uintptr_t>(&Hook_CAI_RespondToNeg) - (target + 5));
    std::memcpy(patch + 1, &jmp_rel, 4);
    std::memset(patch + 5, 0x90, 5);
    std::memcpy(reinterpret_cast<void*>(target), patch, 10);
    DWORD dummy = 0;
    VirtualProtect(reinterpret_cast<void*>(target), 10, old_prot, &dummy);
    FlushInstructionCache(GetCurrentProcess(), reinterpret_cast<void*>(target), 10);

    g_dip.trampoline_addr = reinterpret_cast<uintptr_t>(tramp);
    g_dip.installed = true;
    return true;
}

void UninstallCaiRespondHook() {
    InterlockedExchange(&g_dip.active, 0);
    if (!g_dip.installed) return;

    if (g_state.base != 0 && RVA_CAI_RespondToNeg + 10 <= g_state.image_size) {
        HMODULE mod = GetModuleHandleA("empire.retail.dll");
        if (mod && reinterpret_cast<uintptr_t>(mod) == g_state.base) {
            const uintptr_t target = g_state.base + RVA_CAI_RespondToNeg;
            const auto* actual = reinterpret_cast<const uint8_t*>(target);
            if (actual[0] == 0xE9) {
                DWORD old_prot = 0;
                if (VirtualProtect(reinterpret_cast<void*>(target), 10, PAGE_EXECUTE_READWRITE, &old_prot)) {
                    std::memcpy(reinterpret_cast<void*>(target), kCaiRespondExpected10, 10);
                    DWORD dummy = 0;
                    VirtualProtect(reinterpret_cast<void*>(target), 10, old_prot, &dummy);
                    FlushInstructionCache(GetCurrentProcess(), reinterpret_cast<void*>(target), 10);
                }
            }
        }
    }

    if (g_dip.trampoline_addr != 0) {
        VirtualFree(reinterpret_cast<void*>(g_dip.trampoline_addr), 0, MEM_RELEASE);
        g_dip.trampoline_addr = 0;
    }
    g_dip.installed = false;
}

int __cdecl l_probe_negotiation(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 3) {
        return PushBoolMsg(L, false, "expected (model, faction_a, faction_b)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* fac_a = SehUnwrapUdDiag(L, 2, "faction_a", ud_err, sizeof(ud_err));
    if (!fac_a) return PushBoolMsg(L, false, ud_err);
    void* fac_b = SehUnwrapUdDiag(L, 3, "faction_b", ud_err, sizeof(ud_err));
    if (!fac_b) return PushBoolMsg(L, false, ud_err);

    char out[2048] = {};
    const int ok = SehProbeNegotiation(g_state.base, world, fac_a, fac_b, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_propose_deal(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 4) {
        return PushBoolMsg(L, false, "expected (model, faction_a, faction_b, action_spec [, offer_gold_str [, demand_gold_str]])");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* fac_a = SehUnwrapUdDiag(L, 2, "faction_a", ud_err, sizeof(ud_err));
    if (!fac_a) return PushBoolMsg(L, false, ud_err);
    void* fac_b = SehUnwrapUdDiag(L, 3, "faction_b", ud_err, sizeof(ud_err));
    if (!fac_b) return PushBoolMsg(L, false, ud_err);

    const char* action_spec = "";
    if (g_state.lua.type(L, 4) == kLuaTString) {
        size_t len = 0;
        action_spec = g_state.lua.tolstring(L, 4, &len);
    }
    int32_t offer_gold = 0;
    if (argc >= 5 && g_state.lua.type(L, 5) == kLuaTString) {
        size_t len = 0;
        const char* s = g_state.lua.tolstring(L, 5, &len);
        if (s) offer_gold = std::atoi(s);
    }
    int32_t demand_gold = 0;
    if (argc >= 6 && g_state.lua.type(L, 6) == kLuaTString) {
        size_t len = 0;
        const char* s = g_state.lua.tolstring(L, 6, &len);
        if (s) demand_gold = std::atoi(s);
    }

    char msg[512] = {};
    const int ok = SehProposeDeal(g_state.base, world, fac_a, fac_b, action_spec,
                                  offer_gold, demand_gold, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_enable_diplomacy_hook(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 2 || g_state.lua.type(L, 1) != kLuaTString || g_state.lua.type(L, 2) != kLuaTString) {
        return PushBoolMsg(L, false, "expected (watched_faction_key, rpc_dir [, wait_ms_str])");
    }
    size_t l1 = 0, l2 = 0;
    const char* fkey = g_state.lua.tolstring(L, 1, &l1);
    const char* rpc_dir = g_state.lua.tolstring(L, 2, &l2);
    uint32_t wait_ms = 45000;
    if (argc >= 3 && g_state.lua.type(L, 3) == kLuaTString) {
        size_t l3 = 0;
        const char* ws = g_state.lua.tolstring(L, 3, &l3);
        if (ws && std::atoi(ws) > 0) wait_ms = static_cast<uint32_t>(std::atoi(ws));
    }

    if (!g_dip.cs_init) {
        InitializeCriticalSection(&g_dip.cs);
        g_dip.cs_init = true;
    }
    char err[256] = {};
    if (!InstallCaiRespondHook(err, sizeof(err))) {
        return PushBoolMsg(L, false, err);
    }
    EnterCriticalSection(&g_dip.cs);
    std::snprintf(g_dip.watched_factions, sizeof(g_dip.watched_factions), "%s", fkey ? fkey : "");
    std::snprintf(g_dip.rpc_dir, sizeof(g_dip.rpc_dir), "%s", rpc_dir ? rpc_dir : "");
    g_dip.human_wait_ms = wait_ms;
    g_dip.queue_head = 0;
    g_dip.queue_count = 0;
    LeaveCriticalSection(&g_dip.cs);
    InterlockedExchange(&g_dip.active, 1);

    char msg[1200] = {};
    std::snprintf(msg, sizeof(msg), "diplomacy hook active for %.1000s (wait_ms=%u)",
                  g_dip.watched_factions, wait_ms);
    return PushBoolMsg(L, true, msg);
}

int __cdecl l_disable_diplomacy_hook(lua_State* L) {
    EnsureInit();
    InterlockedExchange(&g_dip.active, 0);
    if (g_dip.cs_init) {
        EnterCriticalSection(&g_dip.cs);
        g_dip.watched_factions[0] = '\0';
        g_dip.queue_head = 0;
        g_dip.queue_count = 0;
        LeaveCriticalSection(&g_dip.cs);
    }
    UninstallCaiRespondHook();
    return PushBoolMsg(L, true, "diplomacy hook disabled");
}

int __cdecl l_pop_incoming_offers(lua_State* L) {
    EnsureInit();
    if (!g_dip.cs_init) {
        return PushBoolMsg(L, true, "[]");
    }
    char json_out[8192] = {};
    size_t pos = 0;
    json_out[pos++] = '[';
    EnterCriticalSection(&g_dip.cs);
    bool first = true;
    while (g_dip.queue_count > 0 && pos + 512 < sizeof(json_out)) {
        const CapturedDeal& d = g_dip.queue[g_dip.queue_head];
        const size_t rem = sizeof(json_out) - pos - 2;  // reserve space for "]\0"
        const int wrote = std::snprintf(
            json_out + pos, rem,
            "%s{\"proposer\":\"%s\",\"recipient\":\"%s\",\"actions\":\"%s\"}",
            first ? "" : ",", d.proposer, d.recipient, d.types_csv);
        if (wrote <= 0 || static_cast<size_t>(wrote) >= rem) {
            break;
        }
        pos += static_cast<size_t>(wrote);
        first = false;
        g_dip.queue_head = (g_dip.queue_head + 1) % kMaxIncomingOffers;
        --g_dip.queue_count;
    }
    LeaveCriticalSection(&g_dip.cs);
    json_out[pos++] = ']';
    json_out[pos] = '\0';
    return PushBoolMsg(L, true, json_out);
}

int __cdecl l_query_treaty(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 1) {
        return PushBoolMsg(L, false, "expected (faction_a [, faction_b])");
    }
    char ud_err[192] = {};
    void* fac_a = SehUnwrapUdDiag(L, 1, "faction_a", ud_err, sizeof(ud_err));
    if (!fac_a) return PushBoolMsg(L, false, ud_err);

    if (argc == 1) {
        char json_out[8192] = {};
        const int ok = SehQueryAllTreaties(g_state.base, fac_a, json_out, sizeof(json_out));
        return PushBoolMsg(L, ok != 0, json_out);
    }

    void* fac_b = SehUnwrapUdDiag(L, 2, "faction_b", ud_err, sizeof(ud_err));
    if (!fac_b) return PushBoolMsg(L, false, ud_err);

    void* world = nullptr;
    if (argc >= 3) {
        world = SehUnwrapUdDiag(L, 3, "model", ud_err, sizeof(ud_err));
        if (!world) return PushBoolMsg(L, false, ud_err);
    }

    char out[256] = {};
    const int ok = SehQueryTreaty(g_state.base, fac_a, fac_b, world, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

bool ReadSanitizedDbKey(void* db_rec, char* out, size_t cap) {
    if (!out || cap < 2) return false;
    out[0] = '\0';
    if (!IsAlignedPtr(db_rec)) return false;
    const uint32_t klen = *reinterpret_cast<const uint32_t*>(db_rec);
    const char* kptr = *reinterpret_cast<const char* const*>(
        static_cast<const uint8_t*>(db_rec) + 8);
    if (!kptr || klen == 0 || klen >= cap) return false;
    for (uint32_t c = 0; c < klen && c + 1 < cap; ++c) {
        const char ch_b = kptr[c];
        out[c] = (ch_b == '"' || ch_b == '\\' || ch_b < 0x20) ? '_' : ch_b;
    }
    out[klen < cap ? klen : cap - 1] = '\0';
    return true;
}

bool ContainsCaseInsensitive(const char* haystack, const char* needle) {
    if (!haystack || !needle || !needle[0]) return false;
    const size_t nlen = std::strlen(needle);
    for (const char* p = haystack; *p; ++p) {
        size_t i = 0;
        while (i < nlen && p[i] &&
               std::tolower(static_cast<unsigned char>(p[i])) ==
                   std::tolower(static_cast<unsigned char>(needle[i]))) {
            ++i;
        }
        if (i == nlen) return true;
    }
    return false;
}

int SiegeItemPriority(const char* key) {
    if (ContainsCaseInsensitive(key, "ram")) return 0;
    if (ContainsCaseInsensitive(key, "tower")) return 1;
    if (ContainsCaseInsensitive(key, "gallery") || ContainsCaseInsensitive(key, "tortoise")) return 2;
    if (ContainsCaseInsensitive(key, "ladder")) return 3;
    return 4;
}

void* ResolveSiegeFromTarget(uintptr_t base, void* target, bool is_garrison,
                             void** force_out, void** gar_out,
                             char* err_out, size_t err_cap) {
    if (force_out) *force_out = nullptr;
    if (gar_out) *gar_out = nullptr;
    const auto weakref_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
    if (is_garrison) {
        if (gar_out) *gar_out = target;
        void* siege = weakref_get(static_cast<uint8_t*>(target) + OFF_Gar_SiegeRef);
        if (!IsAlignedPtr(siege)) {
            if (err_out) std::snprintf(err_out, err_cap, "garrison is not under siege");
            return nullptr;
        }
        if (force_out) {
            void* force = *reinterpret_cast<void* const*>(
                static_cast<const uint8_t*>(siege) + OFF_Siege_Force);
            *force_out = IsAlignedPtr(force) ? force : nullptr;
        }
        return siege;
    }
    void* force = weakref_get(static_cast<uint8_t*>(target) + OFF_Char_ForceRef);
    if (!IsAlignedPtr(force)) {
        if (err_out) std::snprintf(err_out, err_cap, "character has no military force");
        return nullptr;
    }
    if (force_out) *force_out = force;
    void* siege = *reinterpret_cast<void* const*>(
        static_cast<const uint8_t*>(force) + OFF_Force_Siege);
    if (!IsAlignedPtr(siege)) {
        if (err_out) std::snprintf(err_out, err_cap, "character force is not besieging");
        return nullptr;
    }
    if (gar_out) {
        void* gar = weakref_get(static_cast<uint8_t*>(siege) + OFF_Siege_GarRef);
        *gar_out = IsAlignedPtr(gar) ? gar : nullptr;
    }
    return siege;
}

uint32_t ReadPreBattleState(void* world) {
    if (!IsAlignedPtr(world)) return 0;
    void* pb = *reinterpret_cast<void* const*>(
        static_cast<const uint8_t*>(world) + OFF_World_PreBattleMgr);
    if (!IsAlignedPtr(pb)) return 0;
    return *reinterpret_cast<const uint32_t*>(
        static_cast<const uint8_t*>(pb) + OFF_PreBattle_State);
}

int SehProbeSiege(uintptr_t base, void* world, void* target, bool is_garrison,
                  char* json_out, size_t json_cap) {
    std::snprintf(json_out, json_cap, "{}");
    __try {
        const uint32_t pb_state = ReadPreBattleState(world);
        void* force = nullptr;
        void* gar = nullptr;
        char unused_err[128] = {};
        void* siege = ResolveSiegeFromTarget(base, target, is_garrison, &force, &gar, unused_err, sizeof(unused_err));
        if (!siege) {
            std::snprintf(
                json_out, json_cap,
                "{\"has_siege\":false,\"pre_battle_state\":%u,\"can_assault\":false,"
                "\"completed_count\":0,\"queued_count\":0,"
                "\"completed\":[],\"queued\":[],\"available\":[]}",
                pb_state);
            return 1;
        }

        const auto can_assault_fn = reinterpret_cast<fn_Siege_CanAssault>(base + RVA_Siege_CanAssault);
        const bool can_assault = can_assault_fn(siege);
        const uint32_t attr_thresh = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(siege) + OFF_Siege_AttritionThresh);
        const uint32_t turns_besieged = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(siege) + OFF_Siege_TurnsBesieged);
        const uint32_t surr_thresh = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(siege) + OFF_Siege_SurrenderThresh);
        const uint32_t turns_until_attr = (turns_besieged < attr_thresh) ? (attr_thresh - turns_besieged) : 0;
        const uint32_t turns_until_surr = (turns_besieged < surr_thresh) ? (surr_thresh - turns_besieged) : 0;

        void* equip_mgr = *reinterpret_cast<void* const*>(
            static_cast<const uint8_t*>(siege) + OFF_Siege_EquipMgr);
        uint32_t remaining_bp = 0;
        uint32_t completed_count = 0;
        uint32_t queued_count = 0;

        char completed_json[1024] = "[]";
        char queued_json[1024] = "[]";
        char avail_json[1024] = "[]";

        if (IsAlignedPtr(equip_mgr)) {
            remaining_bp = *reinterpret_cast<const uint32_t*>(
                static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_BuildPoints);
            completed_count = *reinterpret_cast<const uint32_t*>(
                static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_CompletedCount);
            queued_count = *reinterpret_cast<const uint32_t*>(
                static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_QueuedCount);

            void** completed_arr = *reinterpret_cast<void***>(
                static_cast<uint8_t*>(equip_mgr) + OFF_EquipMgr_CompletedItems);
            if (IsAlignedPtr(completed_arr) && completed_count > 0) {
                size_t pos = 0;
                completed_json[pos++] = '[';
                bool first = true;
                const uint32_t lim = completed_count > 32 ? 32 : completed_count;
                for (uint32_t i = 0; i < lim; ++i) {
                    char key_buf[128] = {};
                    if (!ReadSanitizedDbKey(completed_arr[i], key_buf, sizeof(key_buf))) continue;
                    if (pos + 160 >= sizeof(completed_json)) break;
                    pos += static_cast<size_t>(std::snprintf(
                        completed_json + pos, sizeof(completed_json) - pos,
                        "%s\"%s\"", first ? "" : ",", key_buf));
                    first = false;
                }
                completed_json[pos++] = ']';
                completed_json[pos] = '\0';
            }

            void** queued_arr = *reinterpret_cast<void***>(
                static_cast<uint8_t*>(equip_mgr) + OFF_EquipMgr_QueuedItems);
            if (IsAlignedPtr(queued_arr) && queued_count > 0) {
                size_t pos = 0;
                queued_json[pos++] = '[';
                bool first = true;
                const uint32_t lim = queued_count > 32 ? 32 : queued_count;
                for (uint32_t i = 0; i < lim; ++i) {
                    void* item = queued_arr[i];
                    if (!IsAlignedPtr(item)) continue;
                    void* db_rec = *reinterpret_cast<void* const*>(
                        static_cast<const uint8_t*>(item) + OFF_SiegeItem_DbRec);
                    char key_buf[128] = {};
                    if (!ReadSanitizedDbKey(db_rec, key_buf, sizeof(key_buf))) continue;
                    const uint32_t prog = *reinterpret_cast<const uint32_t*>(
                        static_cast<const uint8_t*>(item) + OFF_SiegeItem_Progress);
                    const uint8_t done = *reinterpret_cast<const uint8_t*>(
                        static_cast<const uint8_t*>(item) + OFF_SiegeItem_Completed);
                    const uint32_t cost = *reinterpret_cast<const uint32_t*>(
                        static_cast<const uint8_t*>(db_rec) + OFF_DeployableItem_Cost);
                    if (pos + 220 >= sizeof(queued_json)) break;
                    pos += static_cast<size_t>(std::snprintf(
                        queued_json + pos, sizeof(queued_json) - pos,
                        "%s{\"key\":\"%s\",\"progress\":%u,\"cost\":%u,\"completed\":%s}",
                        first ? "" : ",", key_buf, prog, cost, done ? "true" : "false"));
                    first = false;
                }
                queued_json[pos++] = ']';
                queued_json[pos] = '\0';
            }

            TwPoolVector avail = {};
            const auto get_avail = reinterpret_cast<fn_SiegeEquip_GetAvailable>(base + RVA_SiegeEquip_GetAvailable);
            const auto camp_free = reinterpret_cast<fn_CampaignFree>(base + RVA_CampaignFree);
            get_avail(equip_mgr, &avail);
            if (IsAlignedPtr(avail.data) && avail.count > 0) {
                void** recs = reinterpret_cast<void**>(avail.data);
                size_t pos = 0;
                avail_json[pos++] = '[';
                bool first = true;
                const uint32_t lim = avail.count > 32 ? 32 : avail.count;
                for (uint32_t i = 0; i < lim; ++i) {
                    char key_buf[128] = {};
                    if (!ReadSanitizedDbKey(recs[i], key_buf, sizeof(key_buf))) continue;
                    const uint32_t cost = *reinterpret_cast<const uint32_t*>(
                        static_cast<const uint8_t*>(recs[i]) + OFF_DeployableItem_Cost);
                    if (pos + 180 >= sizeof(avail_json)) break;
                    pos += static_cast<size_t>(std::snprintf(
                        avail_json + pos, sizeof(avail_json) - pos,
                        "%s{\"key\":\"%s\",\"cost\":%u}",
                        first ? "" : ",", key_buf, cost));
                    first = false;
                }
                avail_json[pos++] = ']';
                avail_json[pos] = '\0';
            }
            if (avail.data) {
                camp_free(avail.data);
                avail.data = nullptr;
            }
        }

        std::snprintf(
            json_out, json_cap,
            "{\"has_siege\":true,\"can_assault\":%s,"
            "\"turns_besieged\":%u,\"turns_until_attrition\":%u,\"turns_until_surrender\":%u,"
            "\"attrition_threshold\":%u,\"surrender_threshold\":%u,"
            "\"remaining_build_points\":%u,\"pre_battle_state\":%u,"
            "\"completed_count\":%u,\"queued_count\":%u,"
            "\"completed\":%s,\"queued\":%s,\"available\":%s}",
            can_assault ? "true" : "false",
            turns_besieged, turns_until_attr, turns_until_surr,
            attr_thresh, surr_thresh,
            remaining_bp, pb_state,
            completed_count, queued_count,
            completed_json, queued_json, avail_json);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(json_out, json_cap, "SEH exception 0x%08lX during probe_siege", GetExceptionCode());
        return 0;
    }
}

uint32_t CountExistingSiegeItem(void* equip_mgr, void* target_rec) {
    uint32_t total = 0;
    const uint32_t comp_n = *reinterpret_cast<const uint32_t*>(
        static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_CompletedCount);
    void** comp_arr = *reinterpret_cast<void***>(
        static_cast<uint8_t*>(equip_mgr) + OFF_EquipMgr_CompletedItems);
    if (IsAlignedPtr(comp_arr)) {
        const uint32_t lim = comp_n > 32 ? 32 : comp_n;
        for (uint32_t i = 0; i < lim; ++i) {
            if (comp_arr[i] == target_rec) ++total;
        }
    }
    const uint32_t q_n = *reinterpret_cast<const uint32_t*>(
        static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_QueuedCount);
    void** q_arr = *reinterpret_cast<void***>(
        static_cast<uint8_t*>(equip_mgr) + OFF_EquipMgr_QueuedItems);
    if (IsAlignedPtr(q_arr)) {
        const uint32_t lim = q_n > 32 ? 32 : q_n;
        for (uint32_t i = 0; i < lim; ++i) {
            void* item = q_arr[i];
            if (!IsAlignedPtr(item)) continue;
            void* db_rec = *reinterpret_cast<void* const*>(
                static_cast<const uint8_t*>(item) + OFF_SiegeItem_DbRec);
            if (db_rec == target_rec) ++total;
        }
    }
    return total;
}

int SehBuildSiegeEquipment(uintptr_t base, void* world, void* ch, const char* spec,
                           char* msg_out, size_t msg_cap) {
    __try {
        void* force = nullptr;
        void* gar = nullptr;
        void* siege = ResolveSiegeFromTarget(base, ch, false, &force, &gar, msg_out, msg_cap);
        if (!siege) return 0;

        void* equip_mgr = *reinterpret_cast<void* const*>(
            static_cast<const uint8_t*>(siege) + OFF_Siege_EquipMgr);
        if (!IsAlignedPtr(equip_mgr)) {
            std::snprintf(msg_out, msg_cap, "siege equipment manager pointer missing");
            return 0;
        }

        const auto get_avail = reinterpret_cast<fn_SiegeEquip_GetAvailable>(base + RVA_SiegeEquip_GetAvailable);
        const auto add_item = reinterpret_cast<fn_SiegeEquip_AddItem>(base + RVA_SiegeEquip_AddItem);
        const auto camp_free = reinterpret_cast<fn_CampaignFree>(base + RVA_CampaignFree);

        char added_json[1024] = "[";
        size_t pos = 1;
        uint32_t added_count = 0;

        const bool auto_mode = (!spec || !spec[0] || std::strcmp(spec, "auto") == 0);
        if (auto_mode) {
            for (uint32_t step = 0; step < 12; ++step) {
                const uint32_t bp = *reinterpret_cast<const uint32_t*>(
                    static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_BuildPoints);
                TwPoolVector avail = {};
                get_avail(equip_mgr, &avail);
                void* chosen = nullptr;
                int best_prio = 999;
                uint32_t best_cost = 0;
                char chosen_key[128] = {};
                if (IsAlignedPtr(avail.data) && avail.count > 0) {
                    void** recs = reinterpret_cast<void**>(avail.data);
                    const uint32_t lim = avail.count > 32 ? 32 : avail.count;
                    // Prefer at most 1 of each available type (ram -> siege tower -> gallery -> ladder).
                    for (uint32_t i = 0; i < lim; ++i) {
                        if (CountExistingSiegeItem(equip_mgr, recs[i]) >= 1) continue;
                        char kbuf[128] = {};
                        if (!ReadSanitizedDbKey(recs[i], kbuf, sizeof(kbuf))) continue;
                        const uint32_t cost = *reinterpret_cast<const uint32_t*>(
                            static_cast<const uint8_t*>(recs[i]) + OFF_DeployableItem_Cost);
                        if (cost > bp) continue;
                        const int prio = SiegeItemPriority(kbuf);
                        if (!chosen || prio < best_prio || (prio == best_prio && cost > best_cost)) {
                            chosen = recs[i];
                            best_prio = prio;
                            best_cost = cost;
                            std::snprintf(chosen_key, sizeof(chosen_key), "%s", kbuf);
                        }
                    }
                }
                if (avail.data) {
                    camp_free(avail.data);
                    avail.data = nullptr;
                }
                if (!chosen) break;
                if (!add_item(equip_mgr, chosen)) break;
                if (pos + 160 < sizeof(added_json)) {
                    pos += static_cast<size_t>(std::snprintf(
                        added_json + pos, sizeof(added_json) - pos,
                        "%s\"%s\"", added_count == 0 ? "" : ",", chosen_key));
                }
                ++added_count;
            }
        } else {
            char spec_buf[512] = {};
            std::snprintf(spec_buf, sizeof(spec_buf), "%s", spec);
            char* cursor = spec_buf;
            void* siege_tbl = ResolveDbTable(base, world, RVA_DB_DeployableSiegeItems);
            while (cursor && *cursor) {
                char* comma = std::strchr(cursor, ',');
                if (comma) *comma = '\0';
                while (*cursor == ' ' || *cursor == '\t') ++cursor;
                char* end = cursor + std::strlen(cursor);
                while (end > cursor && (end[-1] == ' ' || end[-1] == '\t')) {
                    --end;
                    *end = '\0';
                }
                if (*cursor) {
                    void* rec = siege_tbl ? DbFindRecord(base, siege_tbl, cursor) : nullptr;
                    if (!rec) {
                        std::snprintf(msg_out, msg_cap, "unknown siege equipment key: %s", cursor);
                        return 0;
                    }
                    if (!add_item(equip_mgr, rec)) {
                        std::snprintf(msg_out, msg_cap, "cannot queue siege equipment: %s", cursor);
                        return 0;
                    }
                    if (pos + 160 < sizeof(added_json)) {
                        pos += static_cast<size_t>(std::snprintf(
                            added_json + pos, sizeof(added_json) - pos,
                            "%s\"%s\"", added_count == 0 ? "" : ",", cursor));
                    }
                    ++added_count;
                }
                cursor = comma ? (comma + 1) : nullptr;
            }
        }

        if (pos + 2 <= sizeof(added_json)) {
            added_json[pos++] = ']';
            added_json[pos] = '\0';
        }
        const uint32_t queued_count = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_QueuedCount);
        const uint32_t remaining_bp = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(equip_mgr) + OFF_EquipMgr_BuildPoints);

        std::snprintf(
            msg_out, msg_cap,
            "{\"added\":%s,\"added_count\":%u,\"queued_count\":%u,\"remaining_build_points\":%u}",
            added_json, added_count, queued_count, remaining_bp);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during build_siege_equipment", GetExceptionCode());
        return 0;
    }
}

int SehMaintainSiege(uintptr_t base, void* world, void* ch, char* msg_out, size_t msg_cap) {
    __try {
        void* force = nullptr;
        void* gar = nullptr;
        void* siege = ResolveSiegeFromTarget(base, ch, false, &force, &gar, msg_out, msg_cap);
        if (!siege) return 0;

        void* pb = *reinterpret_cast<void* const*>(
            static_cast<const uint8_t*>(world) + OFF_World_PreBattleMgr);
        if (!IsAlignedPtr(pb)) {
            std::snprintf(msg_out, msg_cap, "{\"maintained\":false,\"already_maintained\":true,\"pre_battle_state\":0}");
            return 1;
        }
        const uint32_t before_state = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(pb) + OFF_PreBattle_State);
        if (before_state != 1) {
            std::snprintf(
                msg_out, msg_cap,
                "{\"maintained\":false,\"already_maintained\":true,\"before_state\":%u,\"after_state\":%u}",
                before_state, before_state);
            return 1;
        }

        const auto maintain_fn = reinterpret_cast<fn_PreBattle_MaintainSiege>(base + RVA_PreBattle_MaintainSiege);
        maintain_fn(pb, ch);
        const uint32_t after_state = ReadPreBattleState(world);
        std::snprintf(
            msg_out, msg_cap,
            "{\"maintained\":true,\"before_state\":%u,\"after_state\":%u}",
            before_state, after_state);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during maintain_siege", GetExceptionCode());
        return 0;
    }
}

int SehInitiateSiegeAssault(uintptr_t base, void* world, void* ch, char* msg_out, size_t msg_cap) {
    __try {
        void* force = nullptr;
        void* gar = nullptr;
        void* siege = ResolveSiegeFromTarget(base, ch, false, &force, &gar, msg_out, msg_cap);
        if (!siege) return 0;
        if (!IsAlignedPtr(gar)) {
            std::snprintf(msg_out, msg_cap, "besieged garrison missing");
            return 0;
        }
        const auto can_assault_fn = reinterpret_cast<fn_Siege_CanAssault>(base + RVA_Siege_CanAssault);
        if (!can_assault_fn(siege)) {
            std::snprintf(msg_out, msg_cap, "siege cannot assault yet (no siege equipment completed, artillery, or breach)");
            return 0;
        }
        const auto assault_fn = reinterpret_cast<fn_World_InitiateSiegeAssault>(base + RVA_World_InitiateSiegeAssault);
        assault_fn(world, ch, gar, 0);
        const uint32_t after_state = ReadPreBattleState(world);
        std::snprintf(
            msg_out, msg_cap,
            "{\"assault_initiated\":true,\"pre_battle_state\":%u}",
            after_state);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during initiate_siege_assault", GetExceptionCode());
        return 0;
    }
}

int __cdecl l_probe_siege(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 2) {
        return PushBoolMsg(L, false, "expected (model, char_or_gar_ud [, \"garrison\"])");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* target = SehUnwrapUdDiag(L, 2, "target", ud_err, sizeof(ud_err));
    if (!target) return PushBoolMsg(L, false, ud_err);

    bool is_garrison = false;
    if (argc >= 3 && g_state.lua.type(L, 3) == kLuaTString) {
        size_t len = 0;
        const char* mode = g_state.lua.tolstring(L, 3, &len);
        if (mode && std::strcmp(mode, "garrison") == 0) is_garrison = true;
    }

    char out[4096] = {};
    const int ok = SehProbeSiege(g_state.base, world, target, is_garrison, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_build_siege_equipment(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 2) {
        return PushBoolMsg(L, false, "expected (model, char_ud [, key_or_auto])");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    const char* spec = "auto";
    if (argc >= 3 && g_state.lua.type(L, 3) == kLuaTString) {
        size_t len = 0;
        const char* s = g_state.lua.tolstring(L, 3, &len);
        if (s) spec = s;
    }
    char msg[1536] = {};
    const int ok = SehBuildSiegeEquipment(g_state.base, world, ch, spec, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_maintain_siege(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, char_ud)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    char msg[256] = {};
    const int ok = SehMaintainSiege(g_state.base, world, ch, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

int __cdecl l_initiate_siege_assault(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, char_ud)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    char msg[256] = {};
    const int ok = SehInitiateSiegeAssault(g_state.base, world, ch, msg, sizeof(msg));
    return PushBoolMsg(L, ok != 0, msg);
}

void* ResolveForceFromChar(uintptr_t base, void* ch, char* err_out, size_t err_cap) {
    if (!IsAlignedPtr(ch)) {
        std::snprintf(err_out, err_cap, "character pointer is null");
        return nullptr;
    }
    const auto weak_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
    void* force = weak_get(static_cast<uint8_t*>(ch) + OFF_Char_ForceRef);
    if (!IsAlignedPtr(force)) {
        std::snprintf(err_out, err_cap, "character has no military force");
        return nullptr;
    }
    return force;
}

bool TryBuildBodyguardCost(uintptr_t base, void* world, void* faction, TwBodyguardCost* out_cost,
                           char* key_out, size_t key_cap, char* err_out, size_t err_cap) {
    std::memset(out_cost, 0, sizeof(*out_cost));
    if (key_out && key_cap > 0) key_out[0] = '\0';
    const auto get_bg = reinterpret_cast<fn_GetBodyguardUnit>(base + RVA_GetBodyguardUnit);
    const auto bg_cost = reinterpret_cast<fn_BodyguardCost>(base + RVA_BodyguardCost);
    const auto cfree = reinterpret_cast<fn_CampaignFree>(base + RVA_CampaignFree);

    TwPtrVector bg_vec = {};
    get_bg(faction, &bg_vec, 0);
    if (bg_vec.count == 0 || !IsAlignedPtr(bg_vec.data)) {
        if (IsAlignedPtr(bg_vec.data)) cfree(bg_vec.data);
        std::snprintf(err_out, err_cap, "faction has no bodyguard unit record");
        return false;
    }
    void* rec = bg_vec.data[0];
    if (!IsAlignedPtr(rec)) {
        cfree(bg_vec.data);
        std::snprintf(err_out, err_cap, "invalid bodyguard unit record");
        return false;
    }
    if (key_out && key_cap > 0) {
        const uint32_t klen = *reinterpret_cast<const uint32_t*>(rec);
        const char* kptr = *reinterpret_cast<const char* const*>(static_cast<const uint8_t*>(rec) + 8);
        if (IsCanonicalPtr(kptr) && klen > 0 && klen < key_cap) {
            for (uint32_t c = 0; c < klen && c + 1 < key_cap; ++c) {
                const char ch_b = kptr[c];
                key_out[c] = (ch_b == '"' || ch_b == '\\' || ch_b < 0x20) ? '_' : ch_b;
            }
            key_out[klen < key_cap ? klen : key_cap - 1] = '\0';
        }
    }
    bg_cost(out_cost, rec, world);
    cfree(bg_vec.data);
    return true;
}

void* FindFactionLandForce(void* faction) {
    if (!IsAlignedPtr(faction)) return nullptr;
    const uint8_t* vec = static_cast<const uint8_t*>(faction) + OFF_Faction_ForceVec;
    const uint32_t count = *reinterpret_cast<const uint32_t*>(vec + 0x08);
    void* const* items = *reinterpret_cast<void* const* const*>(vec + 0x0C);
    if (!IsAlignedPtr(items) || count == 0) return nullptr;
    const uint32_t lim = count > 128 ? 128 : count;
    for (uint32_t i = 0; i < lim; ++i) {
        void* wrapper = items[i];
        if (!IsAlignedPtr(wrapper)) continue;
        void* force = *reinterpret_cast<void* const*>(wrapper);
        if (!IsAlignedPtr(force)) continue;
        const uint8_t is_navy = *reinterpret_cast<const uint8_t*>(
            static_cast<const uint8_t*>(force) + OFF_Force_IsNavy);
        if (is_navy == 0) return force;
    }
    return nullptr;
}

bool PopulateLandCandidates(uintptr_t base, void* creator, void* faction, void* settlement, TwCandVec* out_vec) {
    if (!IsAlignedPtr(creator) || !out_vec) return false;
    void* land_force = FindFactionLandForce(faction);
    if (IsAlignedPtr(land_force)) {
        const auto get_cands = reinterpret_cast<fn_GetLandCandidates>(base + RVA_GetLandCandidates);
        get_cands(creator, out_vec, land_force, 2);
        return true;
    }
    if (IsAlignedPtr(settlement)) {
        void* reg = *reinterpret_cast<void* const*>(
            static_cast<const uint8_t*>(settlement) + OFF_Settlement_Region);
        if (IsAlignedPtr(reg)) {
            void* cand_arg = *reinterpret_cast<void* const*>(
                static_cast<const uint8_t*>(reg) + OFF_Region_CandArg);
            if (IsAlignedPtr(cand_arg)) {
                const auto get_cands_reg = reinterpret_cast<fn_GetLandCandidates>(
                    base + RVA_GetLandCandidatesRegion);
                get_cands_reg(creator, out_vec, cand_arg, 0);
                return true;
            }
        }
    }
    return false;
}

int SehProbeForceManagement(uintptr_t base, void* world, void* faction, void* settlement,
                            char* msg_out, size_t msg_cap) {
    __try {
        if (!IsAlignedPtr(world) || !IsAlignedPtr(faction)) {
            std::snprintf(msg_out, msg_cap, "invalid world or faction pointer");
            return 0;
        }
        const auto force_cap = reinterpret_cast<fn_ForceCap>(base + RVA_ForceCap);
        const auto force_cnt = reinterpret_cast<fn_ForceCount>(base + RVA_ForceCount);
        const auto cands_dtor = reinterpret_cast<fn_CandVecDtor>(base + RVA_CandVecDtor);

        const uint32_t army_count = force_cnt(faction, 1);
        const uint32_t army_cap = force_cap(faction, 1, -1);
        const uint32_t navy_count = force_cnt(faction, 0);
        const uint32_t navy_cap = force_cap(faction, 0, -1);
        const int32_t treasury = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(faction) + OFF_Faction_TreasuryMgr + OFF_Treasury_Amount);

        TwBodyguardCost bg_cost = {};
        char bg_key[128] = {};
        char bg_err[128] = {};
        TryBuildBodyguardCost(base, world, faction, &bg_cost, bg_key, sizeof(bg_key), bg_err, sizeof(bg_err));

        void* creator = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(faction) + OFF_Faction_CharCreator);
        char cands_json[3072] = {};
        size_t pos = 0;
        cands_json[pos++] = '[';
        bool first = true;
        uint32_t cand_total = 0;

        if (IsAlignedPtr(creator)) {
            TwCandVec cvec = {};
            if (PopulateLandCandidates(base, creator, faction, settlement, &cvec)) {
                cand_total = cvec.count;
                const uint32_t limit = cvec.count > 24 ? 24 : cvec.count;
                if (IsAlignedPtr(cvec.data)) {
                    for (uint32_t i = 0; i < limit; ++i) {
                        const uint8_t* entry = cvec.data + i * SIZE_CandEntry;
                        void* cand_ch = *reinterpret_cast<void* const*>(entry + OFF_CandEntry_Char);
                        const uint32_t cost = *reinterpret_cast<const uint32_t*>(entry + OFF_CandEntry_Cost);
                        const uint32_t flags = *reinterpret_cast<const uint32_t*>(entry + OFF_CandEntry_Flags);
                        uint32_t cand_cqi = 0;
                        if (flags == 0 && IsAlignedPtr(cand_ch)) {
                            cand_cqi = *reinterpret_cast<const uint32_t*>(
                                static_cast<const uint8_t*>(cand_ch) + OFF_Entity_Cqi);
                        }
                        const bool affordable = (flags & 1u) == 0 && static_cast<int64_t>(cost) <= treasury;
                        if (pos + 140 >= sizeof(cands_json)) break;
                        pos += static_cast<size_t>(std::snprintf(
                            cands_json + pos, sizeof(cands_json) - pos,
                            "%s{\"index\":%u,\"character_cqi\":%u,\"cost\":%u,\"flags\":%u,\"affordable\":%s}",
                            first ? "" : ",", i, cand_cqi, cost, flags, affordable ? "true" : "false"));
                        first = false;
                    }
                }
                cands_dtor(&cvec);
            }
        }
        cands_json[pos++] = ']';
        cands_json[pos] = '\0';

        std::snprintf(
            msg_out, msg_cap,
            "{\"army_count\":%u,\"army_cap\":%u,\"navy_count\":%u,\"navy_cap\":%u,"
            "\"can_raise_army\":%s,\"treasury\":%d,\"default_bodyguard_key\":\"%s\","
            "\"candidate_count\":%u,\"candidates\":%s}",
            army_count, army_cap, navy_count, navy_cap,
            (army_count < army_cap && IsAlignedPtr(creator)) ? "true" : "false",
            treasury, bg_key, cand_total, cands_json);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during probe_force_management", GetExceptionCode());
        return 0;
    }
}

void* ResolveForceFromUnit(uintptr_t base, void* unit) {
    if (!IsAlignedPtr(unit)) return nullptr;
    const auto weak_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
    void* handle = weak_get(static_cast<uint8_t*>(unit) + OFF_Unit_ForceRef);
    if (!IsAlignedPtr(handle)) return nullptr;
    void* force = *reinterpret_cast<void* const*>(handle);
    return IsAlignedPtr(force) ? force : nullptr;
}

int SehDisbandUnits(uintptr_t base, void* world, void* ch, void* const* units, uint32_t unit_count,
                    char* msg_out, size_t msg_cap) {
    __try {
        void* force = ResolveForceFromChar(base, ch, msg_out, msg_cap);
        if (!force) return 0;
        if (unit_count == 0 || unit_count > 20) {
            std::snprintf(msg_out, msg_cap, "expected 1..20 unit pointers");
            return 0;
        }
        const auto can_disband = reinterpret_cast<fn_CanDisband>(base + RVA_CanDisband);
        const auto disband_fn = reinterpret_cast<fn_DisbandUnits>(base + RVA_DisbandUnits);

        void* valid_units[20] = {};
        for (uint32_t i = 0; i < unit_count; ++i) {
            void* u = units[i];
            if (!IsAlignedPtr(u)) {
                std::snprintf(msg_out, msg_cap, "unit pointer %u is invalid", i);
                return 0;
            }
            if (ResolveForceFromUnit(base, u) != force) {
                std::snprintf(msg_out, msg_cap, "unit %u does not belong to target force", i);
                return 0;
            }
            if (!can_disband(u)) {
                std::snprintf(msg_out, msg_cap, "unit %u cannot be disbanded (commander, last unit, or force locked)", i);
                return 0;
            }
            valid_units[i] = u;
        }

        const uint32_t before_cnt = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(force) + OFF_Force_UnitCount);
        TwPtrVector vec = {unit_count, unit_count, valid_units};
        disband_fn(&vec, world);
        const uint32_t after_cnt = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(force) + OFF_Force_UnitCount);
        std::snprintf(
            msg_out, msg_cap,
            "{\"disbanded\":%u,\"units_before\":%u,\"units_after\":%u}",
            unit_count, before_cnt, after_cnt);
        return (after_cnt < before_cnt) ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during disband_unit", GetExceptionCode());
        return 0;
    }
}

int SehMergeUnits(uintptr_t base, void* ch, void* const* units, uint32_t unit_count,
                  char* msg_out, size_t msg_cap) {
    __try {
        void* force = ResolveForceFromChar(base, ch, msg_out, msg_cap);
        if (!force) return 0;
        if (unit_count < 2 || unit_count > 20) {
            std::snprintf(msg_out, msg_cap, "merge_units requires 2..20 unit pointers");
            return 0;
        }
        const auto merge_fn = reinterpret_cast<fn_MergeUnits>(base + RVA_MergeUnits);

        void* valid_units[20] = {};
        uint32_t valid_count = 0;
        for (uint32_t i = 0; i < unit_count; ++i) {
            void* u = units[i];
            if (!IsAlignedPtr(u)) continue;
            if (ResolveForceFromUnit(base, u) != force) {
                std::snprintf(msg_out, msg_cap, "unit %u does not belong to target force", i);
                return 0;
            }
            valid_units[valid_count++] = u;
        }
        if (valid_count < 2) {
            std::snprintf(msg_out, msg_cap, "fewer than 2 valid units supplied");
            return 0;
        }
        const uint32_t before_cnt = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(force) + OFF_Force_UnitCount);
        TwPtrVector vec = {valid_count, valid_count, valid_units};
        merge_fn(&vec);
        const uint32_t after_cnt = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(force) + OFF_Force_UnitCount);
        std::snprintf(
            msg_out, msg_cap,
            "{\"units_before\":%u,\"units_after\":%u,\"merged_cards\":%u}",
            before_cnt, after_cnt, before_cnt > after_cnt ? (before_cnt - after_cnt) : 0u);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during merge_units", GetExceptionCode());
        return 0;
    }
}

int SehTransferUnits(uintptr_t base, void* src_ch, void* dst_ch, void* const* units, uint32_t unit_count,
                     char* msg_out, size_t msg_cap) {
    __try {
        void* src_force = ResolveForceFromChar(base, src_ch, msg_out, msg_cap);
        if (!src_force) return 0;
        void* dst_force = ResolveForceFromChar(base, dst_ch, msg_out, msg_cap);
        if (!dst_force) return 0;
        if (src_force == dst_force) {
            std::snprintf(msg_out, msg_cap, "source and destination forces must differ");
            return 0;
        }
        if (unit_count == 0 || unit_count > 20) {
            std::snprintf(msg_out, msg_cap, "transfer_units requires 1..20 unit pointers");
            return 0;
        }

        const auto weak_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
        void* src_fac = weak_get(static_cast<uint8_t*>(src_force) + OFF_Force_FactionRef);
        void* dst_fac = weak_get(static_cast<uint8_t*>(dst_force) + OFF_Force_FactionRef);
        if (!IsAlignedPtr(src_fac) || src_fac != dst_fac) {
            std::snprintf(msg_out, msg_cap, "source and destination forces must belong to the same faction");
            return 0;
        }

        const auto force_can_exch = reinterpret_cast<fn_ForceCanExch>(base + RVA_ForceCanExch);
        if (!force_can_exch(src_force, dst_force)) {
            std::snprintf(msg_out, msg_cap, "forces cannot exchange units (army/navy type mismatch)");
            return 0;
        }

        const auto can_xfer_unit = reinterpret_cast<fn_CanTransferUnit>(base + RVA_CanTransferUnit);
        void* valid_units[20] = {};
        for (uint32_t i = 0; i < unit_count; ++i) {
            void* u = units[i];
            if (!IsAlignedPtr(u)) {
                std::snprintf(msg_out, msg_cap, "unit pointer %u is invalid", i);
                return 0;
            }
            if (ResolveForceFromUnit(base, u) != src_force) {
                std::snprintf(msg_out, msg_cap, "unit %u does not belong to source force", i);
                return 0;
            }
            if (!can_xfer_unit(dst_force, u)) {
                std::snprintf(msg_out, msg_cap, "unit %u cannot be transferred (commander/type restriction)", i);
                return 0;
            }
            valid_units[i] = u;
        }

        const uintptr_t vec_vtbl = base + RVA_SimpleVecVtbl;
        TwExchangeData exch = {};
        exch.chars_a_to_b.vtbl = vec_vtbl;
        exch.units_a_to_b.vtbl = vec_vtbl;
        exch.units_a_to_b.capacity = unit_count;
        exch.units_a_to_b.count = unit_count;
        exch.units_a_to_b.data = valid_units;
        exch.agents_a_to_b.vtbl = vec_vtbl;
        exch.chars_b_to_a.vtbl = vec_vtbl;
        exch.units_b_to_a.vtbl = vec_vtbl;
        exch.agents_b_to_a.vtbl = vec_vtbl;

        const auto force_can_with = reinterpret_cast<fn_ForceCanExchangeWith>(base + RVA_ForceCanExchangeWith);
        const auto force_dist_exch = reinterpret_cast<fn_ForceDistExch>(base + RVA_ForceDistExch);
        if (!force_can_with(src_force, &exch.units_b_to_a, &exch.units_a_to_b) ||
            !force_can_with(dst_force, &exch.units_a_to_b, &exch.units_b_to_a)) {
            std::snprintf(msg_out, msg_cap, "exchange rejected (destination full or unit cap exceeded)");
            return 0;
        }
        const uint8_t src_is_navy = *reinterpret_cast<const uint8_t*>(
            static_cast<const uint8_t*>(src_force) + OFF_Force_IsNavy);
        if (src_is_navy == 0) {
            if (!force_dist_exch(src_force, &exch.chars_b_to_a, &exch.chars_a_to_b) ||
                !force_dist_exch(dst_force, &exch.chars_a_to_b, &exch.chars_b_to_a)) {
                std::snprintf(msg_out, msg_cap, "exchange rejected by force/horde constraint");
                return 0;
            }
        }

        const uint32_t src_before = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(src_force) + OFF_Force_UnitCount);
        const uint32_t dst_before = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(dst_force) + OFF_Force_UnitCount);

        void* src_force_mut = src_force;
        void* dst_force_mut = dst_force;
        const auto finalise_exch = reinterpret_cast<fn_FinaliseExchImpl>(base + RVA_FinaliseExchImpl);
        finalise_exch(&src_force_mut, &dst_force_mut, &exch);

        void* src_after_force = weak_get(static_cast<uint8_t*>(src_ch) + OFF_Char_ForceRef);
        uint32_t src_after = 0;
        if (IsAlignedPtr(src_after_force)) {
            src_after = *reinterpret_cast<const uint32_t*>(
                static_cast<const uint8_t*>(src_after_force) + OFF_Force_UnitCount);
        }
        const uint32_t dst_after = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(dst_force) + OFF_Force_UnitCount);

        std::snprintf(
            msg_out, msg_cap,
            "{\"transferred\":%u,\"src_units_before\":%u,\"src_units_after\":%u,"
            "\"dst_units_before\":%u,\"dst_units_after\":%u}",
            unit_count, src_before, src_after, dst_before, dst_after);
        return (dst_after > dst_before) ? 1 : 0;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during transfer_units", GetExceptionCode());
        return 0;
    }
}

const uint8_t* SelectCandidateEntry(const TwCandVec& cvec, int32_t treasury, void* cand_ch,
                                     int32_t cand_idx, void* exclude_ch,
                                     uint32_t* out_cost, char* err_out, size_t err_cap) {
    const uint8_t* chosen = nullptr;
    if (cand_idx >= 0) {
        if (static_cast<uint32_t>(cand_idx) < cvec.count) {
            const uint8_t* entry = cvec.data + static_cast<uint32_t>(cand_idx) * SIZE_CandEntry;
            void* ec = *reinterpret_cast<void* const*>(entry + OFF_CandEntry_Char);
            if (exclude_ch == nullptr || ec != exclude_ch) {
                chosen = entry;
            }
        }
        if (!chosen) {
            std::snprintf(err_out, err_cap, "specified candidate_index %d is invalid or ineligible", cand_idx);
            return nullptr;
        }
    } else {
        for (uint32_t i = 0; i < cvec.count; ++i) {
            const uint8_t* entry = cvec.data + i * SIZE_CandEntry;
            void* ec = *reinterpret_cast<void* const*>(entry + OFF_CandEntry_Char);
            const uint32_t flags = *reinterpret_cast<const uint32_t*>(entry + OFF_CandEntry_Flags);
            if (cand_ch != nullptr) {
                if (ec == cand_ch) {
                    chosen = entry;
                    break;
                }
            } else if ((flags & 1u) == 0 && (exclude_ch == nullptr || ec != exclude_ch)) {
                chosen = entry;
                if (IsAlignedPtr(ec)) break;
            }
        }
        if (!chosen) {
            std::snprintf(err_out, err_cap, cand_ch ? "specified candidate_cqi is not eligible in candidate pool"
                                                    : "no affordable general candidate available");
            return nullptr;
        }
    }
    const uint32_t cost = *reinterpret_cast<const uint32_t*>(chosen + OFF_CandEntry_Cost);
    const uint32_t flags = *reinterpret_cast<const uint32_t*>(chosen + OFF_CandEntry_Flags);
    if ((flags & 1u) != 0 || static_cast<int64_t>(cost) > treasury) {
        std::snprintf(err_out, err_cap, "insufficient or blocked candidate (flags=%u cost=%u treasury=%d)",
                      flags, cost, treasury);
        return nullptr;
    }
    if (out_cost) *out_cost = cost;
    return chosen;
}

int SehRaiseArmy(uintptr_t base, void* world, void* faction, void* settlement,
                 void* cand_ch, int32_t cand_idx, char* msg_out, size_t msg_cap) {
    __try {
        if (!IsAlignedPtr(world) || !IsAlignedPtr(faction) || !IsAlignedPtr(settlement)) {
            std::snprintf(msg_out, msg_cap, "invalid world, faction, or settlement pointer");
            return 0;
        }
        const auto force_cap = reinterpret_cast<fn_ForceCap>(base + RVA_ForceCap);
        const auto force_cnt = reinterpret_cast<fn_ForceCount>(base + RVA_ForceCount);
        const uint32_t acount = force_cnt(faction, 1);
        const uint32_t acap = force_cap(faction, 1, -1);
        if (acount >= acap) {
            std::snprintf(msg_out, msg_cap, "army cap reached (%u/%u)", acount, acap);
            return 0;
        }

        void* creator = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(faction) + OFF_Faction_CharCreator);
        if (!IsAlignedPtr(creator)) {
            std::snprintf(msg_out, msg_cap, "faction character creator is null");
            return 0;
        }

        TwBodyguardCost bg_cost = {};
        if (!TryBuildBodyguardCost(base, world, faction, &bg_cost, nullptr, 0, msg_out, msg_cap)) {
            return 0;
        }

        const auto cands_dtor = reinterpret_cast<fn_CandVecDtor>(base + RVA_CandVecDtor);
        TwCandVec cvec = {};
        const bool populated = PopulateLandCandidates(base, creator, faction, settlement, &cvec);
        if (!populated || cvec.count == 0 || !IsAlignedPtr(cvec.data)) {
            if (populated) cands_dtor(&cvec);
            std::snprintf(msg_out, msg_cap, "no land general candidates available");
            return 0;
        }

        const int32_t treasury = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(faction) + OFF_Faction_TreasuryMgr + OFF_Treasury_Amount);
        uint32_t cost = 0;
        const uint8_t* chosen = SelectCandidateEntry(
            cvec, treasury, cand_ch, cand_idx, nullptr, &cost, msg_out, msg_cap);
        if (!chosen) {
            cands_dtor(&cvec);
            return 0;
        }

        const auto str_ctor = reinterpret_cast<fn_String_ctor>(base + RVA_String_ctor);
        const auto str_dtor = reinterpret_cast<fn_String_dtor>(base + RVA_String_dtor);
        const auto recruit_army = reinterpret_cast<fn_RecruitArmy>(base + RVA_RecruitArmy);
        const auto deduct_treasury = reinterpret_cast<fn_DeductTreasury>(base + RVA_DeductTreasury);

        TwTempString empty_name = {};
        str_ctor(&empty_name, "");
        void* new_force = recruit_army(faction, &empty_name, -1, chosen, settlement, &bg_cost);
        str_dtor(&empty_name);
        cands_dtor(&cvec);

        if (!IsAlignedPtr(new_force)) {
            std::snprintf(msg_out, msg_cap, "RecruitArmy returned null (settlement blocked, under siege, or occupied)");
            return 0;
        }
        if (cost > 0) {
            const int32_t spend = (static_cast<int64_t>(cost) > treasury) ? treasury : static_cast<int32_t>(cost);
            if (spend > 0) {
                deduct_treasury(static_cast<uint8_t*>(faction) + OFF_Faction_TreasuryMgr, spend, 2);
            }
        }
        const uint32_t force_cqi = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(new_force) + OFF_Entity_Cqi);
        std::snprintf(
            msg_out, msg_cap,
            "{\"raised\":true,\"force_cqi\":%u,\"cost\":%u,\"army_count_after\":%u,\"army_cap\":%u}",
            force_cqi, cost, force_cnt(faction, 1), acap);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during raise_army", GetExceptionCode());
        return 0;
    }
}

int SehAppointGeneral(uintptr_t base, void* world, void* target_ch,
                      void* cand_ch, int32_t cand_idx, char* msg_out, size_t msg_cap) {
    __try {
        void* force = ResolveForceFromChar(base, target_ch, msg_out, msg_cap);
        if (!force) return 0;
        const auto weak_get = reinterpret_cast<fn_WeakRef_Get>(base + RVA_WeakRef_Get);
        void* faction = weak_get(static_cast<uint8_t*>(force) + OFF_Force_FactionRef);
        if (!IsAlignedPtr(faction)) {
            std::snprintf(msg_out, msg_cap, "force faction missing");
            return 0;
        }
        if (*reinterpret_cast<const uint8_t*>(static_cast<const uint8_t*>(force) + OFF_Force_IsNavy) != 0) {
            std::snprintf(msg_out, msg_cap, "appoint_general only supports land armies");
            return 0;
        }
        if (cand_ch == target_ch) {
            std::snprintf(msg_out, msg_cap, "candidate is already commanding this army");
            return 0;
        }

        void* creator = *reinterpret_cast<void**>(
            static_cast<uint8_t*>(faction) + OFF_Faction_CharCreator);
        if (!IsAlignedPtr(creator)) {
            std::snprintf(msg_out, msg_cap, "faction character creator is null");
            return 0;
        }

        TwBodyguardCost bg_cost = {};
        if (!TryBuildBodyguardCost(base, world, faction, &bg_cost, nullptr, 0, msg_out, msg_cap)) {
            return 0;
        }

        const auto get_cands = reinterpret_cast<fn_GetLandCandidates>(base + RVA_GetLandCandidates);
        const auto cands_dtor = reinterpret_cast<fn_CandVecDtor>(base + RVA_CandVecDtor);
        const auto copy_cand = reinterpret_cast<fn_CopyCand>(base + RVA_CopyCand);
        const auto recruit_cmd = reinterpret_cast<fn_RecruitCmdCore>(base + RVA_RecruitCmdCore);
        const auto deduct_treasury = reinterpret_cast<fn_DeductTreasury>(base + RVA_DeductTreasury);

        TwCandVec cvec = {};
        get_cands(creator, &cvec, force, 2);
        if (cvec.count == 0 || !IsAlignedPtr(cvec.data)) {
            cands_dtor(&cvec);
            std::snprintf(msg_out, msg_cap, "no replacement general candidates available");
            return 0;
        }

        const int32_t treasury = *reinterpret_cast<const int32_t*>(
            static_cast<const uint8_t*>(faction) + OFF_Faction_TreasuryMgr + OFF_Treasury_Amount);
        uint32_t cost = 0;
        const uint8_t* chosen = SelectCandidateEntry(
            cvec, treasury, cand_ch, cand_idx, target_ch, &cost, msg_out, msg_cap);
        if (!chosen) {
            cands_dtor(&cvec);
            return 0;
        }

        TwCandValue cand_copy = {};
        copy_cand(&cand_copy, chosen);
        cands_dtor(&cvec);

        void* appointed = recruit_cmd(creator, cand_copy, force, &bg_cost);
        if (!IsAlignedPtr(appointed)) {
            std::snprintf(msg_out, msg_cap, "RecruitCommanderToForce returned null");
            return 0;
        }
        if (cost > 0) {
            const int32_t spend = (static_cast<int64_t>(cost) > treasury) ? treasury : static_cast<int32_t>(cost);
            if (spend > 0) {
                deduct_treasury(static_cast<uint8_t*>(faction) + OFF_Faction_TreasuryMgr, spend, 2);
            }
        }
        const uint32_t new_cqi = *reinterpret_cast<const uint32_t*>(
            static_cast<const uint8_t*>(appointed) + OFF_Entity_Cqi);
        std::snprintf(
            msg_out, msg_cap,
            "{\"appointed\":true,\"character_cqi\":%u,\"cost\":%u}",
            new_cqi, cost);
        return 1;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(msg_out, msg_cap, "SEH exception 0x%08lX during appoint_general", GetExceptionCode());
        return 0;
    }
}

int __cdecl l_probe_force_management(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    if (g_state.lua.gettop(L) < 2) {
        return PushBoolMsg(L, false, "expected (model, faction_ud)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* faction = SehUnwrapUdDiag(L, 2, "faction", ud_err, sizeof(ud_err));
    if (!faction) return PushBoolMsg(L, false, ud_err);
    void* settlement = nullptr;
    if (g_state.lua.gettop(L) >= 3 && g_state.lua.type(L, 3) == kLuaTUserdata) {
        settlement = SehUnwrapUdDiag(L, 3, "settlement", ud_err, sizeof(ud_err));
    }

    char out[4096] = {};
    const int ok = SehProbeForceManagement(g_state.base, world, faction, settlement, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_disband_unit(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 3) {
        return PushBoolMsg(L, false, "expected (model, char_ud, unit_ud...)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    void* units[20] = {};
    uint32_t ucnt = 0;
    for (int idx = 3; idx <= argc && ucnt < 20; ++idx) {
        void* u = SehUnwrapUdDiag(L, idx, "unit", ud_err, sizeof(ud_err));
        if (!u) return PushBoolMsg(L, false, ud_err);
        units[ucnt++] = u;
    }
    char out[256] = {};
    const int ok = SehDisbandUnits(g_state.base, world, ch, units, ucnt, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_merge_units(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 4) {
        return PushBoolMsg(L, false, "expected (model, char_ud, unit_ud1, unit_ud2...)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!ch) return PushBoolMsg(L, false, ud_err);

    void* units[20] = {};
    uint32_t ucnt = 0;
    for (int idx = 3; idx <= argc && ucnt < 20; ++idx) {
        void* u = SehUnwrapUdDiag(L, idx, "unit", ud_err, sizeof(ud_err));
        if (!u) return PushBoolMsg(L, false, ud_err);
        units[ucnt++] = u;
    }
    char out[256] = {};
    const int ok = SehMergeUnits(g_state.base, ch, units, ucnt, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_transfer_units(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 4) {
        return PushBoolMsg(L, false, "expected (model, src_char_ud, dst_char_ud, unit_ud1...)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* src_ch = SehUnwrapUdDiag(L, 2, "src_char", ud_err, sizeof(ud_err));
    if (!src_ch) return PushBoolMsg(L, false, ud_err);
    void* dst_ch = SehUnwrapUdDiag(L, 3, "dst_char", ud_err, sizeof(ud_err));
    if (!dst_ch) return PushBoolMsg(L, false, ud_err);

    void* units[20] = {};
    uint32_t ucnt = 0;
    for (int idx = 4; idx <= argc && ucnt < 20; ++idx) {
        void* u = SehUnwrapUdDiag(L, idx, "unit", ud_err, sizeof(ud_err));
        if (!u) return PushBoolMsg(L, false, ud_err);
        units[ucnt++] = u;
    }
    char out[256] = {};
    const int ok = SehTransferUnits(g_state.base, src_ch, dst_ch, units, ucnt, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

bool ParseOptionalCandidateArg(lua_State* L, int arg_idx, void** out_cand_ch, int32_t* out_cand_idx,
                             char* err_out, size_t err_cap) {
    *out_cand_ch = nullptr;
    *out_cand_idx = -1;
    if (g_state.lua.gettop(L) < arg_idx) return true;
    const int t = g_state.lua.type(L, arg_idx);
    if (t == kLuaTUserdata) {
        *out_cand_ch = SehUnwrapUdDiag(L, arg_idx, "cand_char", err_out, err_cap);
        return *out_cand_ch != nullptr;
    }
    if (t == kLuaTString) {
        size_t len = 0;
        const char* s = g_state.lua.tolstring(L, arg_idx, &len);
        if (s && std::strncmp(s, "index:", 6) == 0 && s[6] >= '0' && s[6] <= '9') {
            *out_cand_idx = std::atoi(s + 6);
        }
    }
    return true;
}

int __cdecl l_raise_army(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 3) {
        return PushBoolMsg(L, false, "expected (model, faction_ud, settlement_ud [, cand_char_ud_or_index])");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* faction = SehUnwrapUdDiag(L, 2, "faction", ud_err, sizeof(ud_err));
    if (!faction) return PushBoolMsg(L, false, ud_err);
    void* settlement = SehUnwrapUdDiag(L, 3, "settlement", ud_err, sizeof(ud_err));
    if (!settlement) return PushBoolMsg(L, false, ud_err);
    void* cand_ch = nullptr;
    int32_t cand_idx = -1;
    if (!ParseOptionalCandidateArg(L, 4, &cand_ch, &cand_idx, ud_err, sizeof(ud_err))) {
        return PushBoolMsg(L, false, ud_err);
    }
    char out[256] = {};
    const int ok = SehRaiseArmy(g_state.base, world, faction, settlement, cand_ch, cand_idx, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

int __cdecl l_appoint_general(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 2) {
        return PushBoolMsg(L, false, "expected (model, char_ud [, cand_char_ud_or_index])");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);
    void* target_ch = SehUnwrapUdDiag(L, 2, "char", ud_err, sizeof(ud_err));
    if (!target_ch) return PushBoolMsg(L, false, ud_err);
    void* cand_ch = nullptr;
    int32_t cand_idx = -1;
    if (!ParseOptionalCandidateArg(L, 3, &cand_ch, &cand_idx, ud_err, sizeof(ud_err))) {
        return PushBoolMsg(L, false, ud_err);
    }
    char out[256] = {};
    const int ok = SehAppointGeneral(g_state.base, world, target_ch, cand_ch, cand_idx, out, sizeof(out));
    return PushBoolMsg(L, ok != 0, out);
}

struct TerrainBinHeader {
    char magic[8];
    uint32_t width;
    uint32_t height;
    uint32_t pf_width;
    uint32_t pf_height;
    uint32_t gt_count;
    uint32_t bridge_count;
    uint32_t flags;
};

struct TerrainProbeSummary {
    uint32_t width;
    uint32_t height;
    uint32_t pf_width;
    uint32_t pf_height;
    uint32_t gt_count;
    uint32_t bridge_count;
    uint32_t passable_count;
    uint32_t sea_count;
    uint32_t forest_count;
    uint32_t mountain_count;
    uint32_t river_count;
    uint32_t impassable_count;
    uint32_t flags;
    uint32_t sample_count;
    uint16_t sample_bridges_x[12];
    uint16_t sample_bridges_y[12];
};

bool SehReadTerrainDims(void* world, TerrainProbeSummary* out_sum,
                        uint8_t** out_cm_tiles, uint8_t** out_pf_tiles,
                        void*** out_gt_ptrs, void** out_cmap,
                        char* err_out, size_t err_cap) {
    *out_cm_tiles = nullptr;
    *out_pf_tiles = nullptr;
    *out_gt_ptrs = nullptr;
    *out_cmap = nullptr;
    std::memset(out_sum, 0, sizeof(*out_sum));

    __try {
        const uint8_t* w = static_cast<const uint8_t*>(world);
        void* pf = *reinterpret_cast<void* const*>(w + OFF_World_Pathfinder);
        void* const* cmap_holder = *reinterpret_cast<void* const* const*>(w + OFF_World_CampaignMapHolder);
        void* cmap = (IsAlignedPtr(cmap_holder)) ? *cmap_holder : nullptr;

        uint32_t cm_w = 0, cm_h = 0, gt_cnt = 0;
        uint8_t* cm_tiles = nullptr;
        void** gt_ptrs = nullptr;

        if (IsAlignedPtr(cmap)) {
            const uint8_t* cm = static_cast<const uint8_t*>(cmap);
            const uint32_t th_cnt = *reinterpret_cast<const uint32_t*>(cm + OFF_CampaignMap_TheatresCount);
            void* const* th_ptrs = *reinterpret_cast<void* const* const*>(cm + OFF_CampaignMap_TheatresPtrs);
            if (th_cnt > 0 && IsAlignedPtr(th_ptrs) && IsAlignedPtr(th_ptrs[0])) {
                const uint8_t* th = static_cast<const uint8_t*>(th_ptrs[0]);
                cm_w = *reinterpret_cast<const uint32_t*>(th + OFF_Theatre_GridWidth);
                cm_h = *reinterpret_cast<const uint32_t*>(th + OFF_Theatre_GridHeight);
                cm_tiles = *reinterpret_cast<uint8_t* const*>(th + OFF_Theatre_GridTiles);
            }
            gt_cnt = *reinterpret_cast<const uint32_t*>(cm + OFF_CampaignMap_GroundTypesCount);
            gt_ptrs = *reinterpret_cast<void** const*>(cm + OFF_CampaignMap_GroundTypesPtrs);
        }

        uint32_t pf_w = 0, pf_h = 0;
        uint8_t* pf_tiles = nullptr;
        if (IsAlignedPtr(pf)) {
            const uint8_t* pfb = static_cast<const uint8_t*>(pf);
            pf_w = *reinterpret_cast<const uint32_t*>(pfb + OFF_Pathfinder_Width);
            pf_h = *reinterpret_cast<const uint32_t*>(pfb + OFF_Pathfinder_Height);
            pf_tiles = *reinterpret_cast<uint8_t* const*>(pfb + OFF_Pathfinder_Tiles);
        }

        const uint32_t use_w = (cm_w > 0) ? cm_w : pf_w;
        const uint32_t use_h = (cm_h > 0) ? cm_h : pf_h;
        if (use_w == 0 || use_h == 0 || use_w > 4096 || use_h > 4096) {
            std::snprintf(err_out, err_cap,
                          "invalid campaign map dims cm=%ux%u pf=%ux%u",
                          cm_w, cm_h, pf_w, pf_h);
            return false;
        }
        if ((!cm_tiles && !pf_tiles) || gt_cnt > 256) {
            std::snprintf(err_out, err_cap,
                          "missing grid buffers cm_tiles=%p pf_tiles=%p gt_cnt=%u",
                          cm_tiles, pf_tiles, gt_cnt);
            return false;
        }

        out_sum->width = use_w;
        out_sum->height = use_h;
        out_sum->pf_width = pf_w;
        out_sum->pf_height = pf_h;
        out_sum->gt_count = gt_cnt;
        if (cm_tiles && cm_w == use_w && cm_h == use_h) {
            out_sum->flags |= 1u;
            *out_cm_tiles = cm_tiles;
        }
        if (pf_tiles && pf_w == use_w && pf_h == use_h) {
            out_sum->flags |= 2u;
            *out_pf_tiles = pf_tiles;
        }
        *out_gt_ptrs = gt_ptrs;
        *out_cmap = cmap;
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap,
                      "SEH exception 0x%08lX reading terrain dims", GetExceptionCode());
        return false;
    }
}

bool SehFillTerrainTiles(const uint8_t* cm_tiles, const uint8_t* pf_tiles,
                         void* const* gt_ptrs, uint32_t gt_count, void* cmap,
                         TerrainProbeSummary* summary, uint16_t* dst_tiles,
                         char* err_out, size_t err_cap) {
    __try {
        uint8_t cgt_map[256];
        for (uint32_t i = 0; i < 256; ++i) {
            cgt_map[i] = 31;
        }
        if (gt_ptrs && gt_count > 0 && gt_count <= 256) {
            for (uint32_t g = 0; g < gt_count; ++g) {
                void* gt = gt_ptrs[g];
                if (IsAlignedPtr(gt)) {
                    const uint32_t ev = *reinterpret_cast<const uint32_t*>(
                        static_cast<const uint8_t*>(gt) + OFF_GroundType_CgtEnum);
                    cgt_map[g] = (ev <= 17u) ? static_cast<uint8_t>(ev) : 31u;
                }
            }
        }

        uint32_t reg_cnt = 0;
        void* const* reg_ptrs = nullptr;
        if (IsAlignedPtr(cmap)) {
            const uint8_t* cm = static_cast<const uint8_t*>(cmap);
            reg_cnt = *reinterpret_cast<const uint32_t*>(cm + OFF_CampaignMap_RegionsCount);
            reg_ptrs = *reinterpret_cast<void* const* const*>(cm + OFF_CampaignMap_RegionsPtrs);
            if (!IsAlignedPtr(reg_ptrs)) {
                reg_cnt = 0;
            }
        }

        const uint32_t w = summary->width;
        const uint32_t h = summary->height;
        for (uint32_t y = 0; y < h; ++y) {
            const uint32_t row_off = y * w;
            for (uint32_t x = 0; x < w; ++x) {
                const uint32_t idx = row_off + x;
                uint16_t cgt = 31u;
                bool is_bridge = false;
                bool cm6_nonzero = false;

                if (cm_tiles) {
                    const uint8_t* t = cm_tiles + (idx * 8u);
                    const uint8_t gt_idx = t[2];
                    cgt = cgt_map[gt_idx] & 0x1Fu;
                    cm6_nonzero = (t[6] != 0);

                    const uint16_t raw_area = *reinterpret_cast<const uint16_t*>(t);
                    const uint32_t r_idx = raw_area & 0x1FFu;
                    const uint32_t a_idx = raw_area >> 9;
                    if (r_idx != 0x1FFu && a_idx != 0x7Fu && r_idx < reg_cnt) {
                        void* reg_obj = reg_ptrs[r_idx];
                        if (IsAlignedPtr(reg_obj)) {
                            const uint8_t* rb = static_cast<const uint8_t*>(reg_obj);
                            const uint32_t acnt = *reinterpret_cast<const uint32_t*>(rb + OFF_CampaignRegion_AreaCount);
                            void* const* aptrs = *reinterpret_cast<void* const* const*>(rb + OFF_CampaignRegion_AreaPtrs);
                            if (a_idx < acnt && IsAlignedPtr(aptrs) && IsAlignedPtr(aptrs[a_idx])) {
                                const uint32_t atype = *reinterpret_cast<const uint32_t*>(aptrs[a_idx]);
                                if (atype == 3u) {
                                    is_bridge = true;
                                }
                            }
                        }
                    }
                }

                uint16_t pf_class = 0;
                bool land_passable = false;
                bool is_sea = false;
                bool edge_barrier = false;
                if (pf_tiles) {
                    const uint8_t* pt = pf_tiles + (idx * 8u);
                    const uint16_t pflags = *reinterpret_cast<const uint16_t*>(pt + 6);
                    pf_class = (pflags >> 12) & 0x0Fu;
                    // pf_class 0 is open land; pf_class 4 (0x4000) is dynamically occupied settlement/army on land.
                    land_passable = (pf_class == 0u || pf_class == 4u);
                    is_sea = (pf_class == 1u || pf_class == 8u);
                    for (int d = 0; d < 6; ++d) {
                        if ((pt[d] & 0x80u) != 0) {
                            edge_barrier = true;
                            break;
                        }
                    }
                } else {
                    is_sea = (cgt == 12u || cgt == 13u || cgt == 14u);
                    land_passable = (!is_sea && cgt != 8u && cgt != 15u);
                }

                if (is_bridge) {
                    summary->bridge_count += 1;
                    if (summary->sample_count < 12) {
                        summary->sample_bridges_x[summary->sample_count] = static_cast<uint16_t>(x);
                        summary->sample_bridges_y[summary->sample_count] = static_cast<uint16_t>(y);
                        summary->sample_count += 1;
                    }
                }
                if (land_passable) summary->passable_count += 1;
                else if (is_sea) summary->sea_count += 1;
                else summary->impassable_count += 1;

                if (cgt == 4u || cgt == 5u || cgt == 6u || cgt == 11u) summary->forest_count += 1;
                if (cgt == 8u) summary->mountain_count += 1;
                if (cgt == 15u) summary->river_count += 1;

                uint16_t packed = static_cast<uint16_t>(cgt & 0x1Fu);
                if (land_passable) packed |= 0x0020u;
                if (is_sea) packed |= 0x0040u;
                if (is_bridge) packed |= 0x0080u;
                packed |= static_cast<uint16_t>((pf_class & 0x0Fu) << 8);
                if (edge_barrier) packed |= 0x1000u;
                if (cm6_nonzero) packed |= 0x2000u;
                dst_tiles[idx] = packed;
            }
        }
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        std::snprintf(err_out, err_cap,
                      "SEH exception 0x%08lX reading terrain grid", GetExceptionCode());
        return false;
    }
}

bool WriteTerrainBinAtomic(const char* out_path, const TerrainProbeSummary& sum,
                           const uint16_t* tiles, char* err_out, size_t err_cap) {
    wchar_t dst_w[1024] = {};
    if (!Utf8OrAcpToWide(out_path, dst_w, 1024)) {
        std::snprintf(err_out, err_cap, "Invalid UTF-8 path for terrain bin");
        return false;
    }
    wchar_t tmp_w[1040] = {};
    if (_snwprintf(tmp_w, 1040, L"%s.tmp", dst_w) <= 0) {
        std::snprintf(err_out, err_cap, "Terrain temp path too long");
        return false;
    }
    tmp_w[1039] = L'\0';
    HANDLE h = CreateFileW(tmp_w, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                           nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) {
        std::snprintf(err_out, err_cap, "CreateFileW failed (%lu) for %s", GetLastError(), out_path);
        return false;
    }
    TerrainBinHeader hdr = {};
    std::memcpy(hdr.magic, "TWTERR01", 8);
    hdr.width = sum.width;
    hdr.height = sum.height;
    hdr.pf_width = sum.pf_width;
    hdr.pf_height = sum.pf_height;
    hdr.gt_count = sum.gt_count;
    hdr.bridge_count = sum.bridge_count;
    hdr.flags = sum.flags;

    DWORD written = 0;
    const BOOL ok_hdr = WriteFile(h, &hdr, sizeof(hdr), &written, nullptr) && written == sizeof(hdr);
    const DWORD byte_len = sum.width * sum.height * static_cast<DWORD>(sizeof(uint16_t));
    BOOL ok_body = FALSE;
    if (ok_hdr) {
        DWORD total = 0;
        const uint8_t* ptr = reinterpret_cast<const uint8_t*>(tiles);
        ok_body = TRUE;
        while (total < byte_len) {
            DWORD chunk = 0;
            if (!WriteFile(h, ptr + total, byte_len - total, &chunk, nullptr) || chunk == 0) {
                ok_body = FALSE;
                break;
            }
            total += chunk;
        }
    }
    CloseHandle(h);
    if (!ok_hdr || !ok_body) {
        DeleteFileW(tmp_w);
        std::snprintf(err_out, err_cap, "WriteFile failed (%lu) writing terrain bin", GetLastError());
        return false;
    }
    if (!MoveFileReplaceWithRetryW(tmp_w, dst_w, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        DeleteFileW(tmp_w);
        std::snprintf(err_out, err_cap, "MoveFileExW failed (%lu) to %s", GetLastError(), out_path);
        return false;
    }
    return true;
}

int __cdecl l_write_file_atomic(lua_State* L) {
    EnsureInit();
    const int argc = g_state.lua.gettop(L);
    if (argc < 2 || g_state.lua.type(L, 1) != kLuaTString || g_state.lua.type(L, 2) != kLuaTString) {
        return PushBoolMsg(L, false, "expected (path, content)");
    }
    size_t path_len = 0, body_len = 0;
    const char* path = g_state.lua.tolstring(L, 1, &path_len);
    const char* body = g_state.lua.tolstring(L, 2, &body_len);
    if (!path || path_len == 0) {
        return PushBoolMsg(L, false, "empty path");
    }
    DWORD err = 0;
    if (!WriteBytesFileAtomicUtf8(path, body ? body : "", static_cast<DWORD>(body_len), &err)) {
        char msg[128] = {};
        std::snprintf(msg, sizeof(msg), "write_file_atomic failed (%lu)", err);
        return PushBoolMsg(L, false, msg);
    }
    return PushBoolMsg(L, true, "ok");
}

int __cdecl l_probe_terrain_map(lua_State* L) {
    EnsureInit();
    if (!g_state.ok) return PushBoolMsg(L, false, g_state.status);
    const int argc = g_state.lua.gettop(L);
    if (argc < 2) {
        return PushBoolMsg(L, false, "expected (model, out_bin_path)");
    }
    char ud_err[192] = {};
    void* world = SehUnwrapUdDiag(L, 1, "model", ud_err, sizeof(ud_err));
    if (!world) return PushBoolMsg(L, false, ud_err);

    if (g_state.lua.type(L, 2) != kLuaTString) {
        return PushBoolMsg(L, false, "arg 2 (out_bin_path) must be string");
    }
    size_t plen = 0;
    const char* raw_path = g_state.lua.tolstring(L, 2, &plen);
    if (!raw_path || plen == 0 || plen >= MAX_PATH - 8) {
        return PushBoolMsg(L, false, "invalid out_bin_path length");
    }

    char clean_path[MAX_PATH] = {};
    for (size_t i = 0; i < plen && i < sizeof(clean_path) - 1; ++i) {
        clean_path[i] = (raw_path[i] == '\\') ? '/' : raw_path[i];
    }

    TerrainProbeSummary sum = {};
    uint8_t* cm_tiles = nullptr;
    uint8_t* pf_tiles = nullptr;
    void** gt_ptrs = nullptr;
    void* cmap = nullptr;
    char err[256] = {};
    if (!SehReadTerrainDims(world, &sum, &cm_tiles, &pf_tiles, &gt_ptrs, &cmap, err, sizeof(err))) {
        return PushBoolMsg(L, false, err);
    }

    const size_t tile_count = static_cast<size_t>(sum.width) * static_cast<size_t>(sum.height);
    uint16_t* buf = static_cast<uint16_t*>(
        HeapAlloc(GetProcessHeap(), 0, tile_count * sizeof(uint16_t)));
    if (!buf) {
        return PushBoolMsg(L, false, "HeapAlloc failed for terrain grid");
    }

    const bool filled = SehFillTerrainTiles(
        cm_tiles, pf_tiles, gt_ptrs, sum.gt_count, cmap, &sum, buf, err, sizeof(err));
    bool wrote = false;
    if (filled) {
        wrote = WriteTerrainBinAtomic(clean_path, sum, buf, err, sizeof(err));
    }
    HeapFree(GetProcessHeap(), 0, buf);
    if (!filled || !wrote) {
        return PushBoolMsg(L, false, err);
    }

    char bridges_json[256] = "[";
    size_t bpos = 1;
    for (uint32_t i = 0; i < sum.sample_count && bpos + 24 < sizeof(bridges_json); ++i) {
        const int n = std::snprintf(
            bridges_json + bpos, sizeof(bridges_json) - bpos,
            "%s[%u,%u]", (i > 0) ? "," : "",
            static_cast<unsigned>(sum.sample_bridges_x[i]),
            static_cast<unsigned>(sum.sample_bridges_y[i]));
        if (n > 0) bpos += static_cast<size_t>(n);
    }
    std::snprintf(bridges_json + bpos, sizeof(bridges_json) - bpos, "]");

    char out[1024] = {};
    std::snprintf(
        out, sizeof(out),
        "{\"width\":%u,\"height\":%u,\"pf_width\":%u,\"pf_height\":%u,"
        "\"gt_count\":%u,\"landbridges\":%u,\"passable\":%u,\"sea\":%u,"
        "\"forest\":%u,\"mountain\":%u,\"river\":%u,\"impassable\":%u,"
        "\"flags\":%u,\"bin_path\":\"%s\",\"sample_landbridges\":%s}",
        sum.width, sum.height, sum.pf_width, sum.pf_height,
        sum.gt_count, sum.bridge_count, sum.passable_count, sum.sea_count,
        sum.forest_count, sum.mountain_count, sum.river_count, sum.impassable_count,
        sum.flags, clean_path, bridges_json);
    return PushBoolMsg(L, true, out);
}

void RegisterFn(lua_State* L, const char* name, lua_CFunction fn) {
    g_state.lua.pushcclosure(L, fn, 0);
    g_state.lua.setfield(L, -2, name);
}

}  // namespace

extern "C" int __cdecl luaopen_state_writer(lua_State* L) {
    EnsureInit();
    if (!g_state.lua.createtable) {
        return 0;
    }
    g_state.lua.createtable(L, 0, 32);
    RegisterFn(L, "version", l_version);
    RegisterFn(L, "save_experiment_checkpoint", l_save_experiment_checkpoint);
    RegisterFn(L, "probe_slot", l_probe_slot);
    RegisterFn(L, "probe_faction_finance", l_probe_faction_finance);
    RegisterFn(L, "attack_garrison", l_attack_garrison);
    RegisterFn(L, "construct_building", l_construct_building);
    RegisterFn(L, "repair_building", l_repair_building);
    RegisterFn(L, "cancel_construction", l_cancel_construction);
    RegisterFn(L, "probe_character_recruit", l_probe_character_recruit);
    RegisterFn(L, "recruit_unit", l_recruit_unit);
    RegisterFn(L, "probe_negotiation", l_probe_negotiation);
    RegisterFn(L, "query_treaty", l_query_treaty);
    RegisterFn(L, "propose_deal", l_propose_deal);
    RegisterFn(L, "enable_diplomacy_hook", l_enable_diplomacy_hook);
    RegisterFn(L, "disable_diplomacy_hook", l_disable_diplomacy_hook);
    RegisterFn(L, "pop_incoming_offers", l_pop_incoming_offers);
    RegisterFn(L, "probe_siege", l_probe_siege);
    RegisterFn(L, "build_siege_equipment", l_build_siege_equipment);
    RegisterFn(L, "maintain_siege", l_maintain_siege);
    RegisterFn(L, "initiate_siege_assault", l_initiate_siege_assault);
    RegisterFn(L, "probe_force_management", l_probe_force_management);
    RegisterFn(L, "disband_unit", l_disband_unit);
    RegisterFn(L, "merge_units", l_merge_units);
    RegisterFn(L, "transfer_units", l_transfer_units);
    RegisterFn(L, "raise_army", l_raise_army);
    RegisterFn(L, "appoint_general", l_appoint_general);
    RegisterFn(L, "probe_terrain_map", l_probe_terrain_map);
    RegisterFn(L, "write_file_atomic", l_write_file_atomic);
    return 1;
}

BOOL WINAPI DllMain(HINSTANCE, DWORD fdwReason, LPVOID lpvReserved) {
    if (fdwReason == DLL_PROCESS_DETACH && lpvReserved == nullptr) {
        // Explicit FreeLibrary (e.g. Attila closing campaign Lua on quit-to-menu or reload):
        // restore CAI_RespondToNeg prologue so subsequent loads see clean engine bytes.
        UninstallCaiRespondHook();
        if (g_dip.cs_init) {
            DeleteCriticalSection(&g_dip.cs);
            g_dip.cs_init = false;
        }
    }
    return TRUE;
}
