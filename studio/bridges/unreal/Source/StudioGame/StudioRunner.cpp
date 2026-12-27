#include "StudioRunner.h"

#include "Camera/CameraComponent.h"
#include "Components/CapsuleComponent.h"
#include "Components/InputComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "Framework/Application/SlateApplication.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/PlayerInput.h"
#include "GameFramework/SpringArmComponent.h"
#include "Misc/CoreDelegates.h"
#include "Slate/SceneViewport.h"

AStudioRunner::AStudioRunner()
{
    PrimaryActorTick.bCanEverTick = true;
    AutoPossessPlayer = EAutoReceiveInput::Player0;
    AutoPossessAI = EAutoPossessAI::Disabled;
    bReplicates = false;
    bUseControllerRotationPitch = false;
    bUseControllerRotationYaw = false;
    bUseControllerRotationRoll = false;

    GetCapsuleComponent()->InitCapsuleSize(BodyRadius, BodyHalfHeight);
    GetMesh()->SetRelativeLocationAndRotation(FVector(0, 0, -BodyHalfHeight), FRotator(0, MeshYaw, 0));
    GetMesh()->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    GetMesh()->SetOwnerNoSee(false);
    UCharacterMovementComponent* Movement = GetCharacterMovement();
    Movement->bOrientRotationToMovement = true;
    Movement->RotationRate = FRotator(0, 600, 0);
    Movement->AirControl = .35f;
    Movement->MaxWalkSpeed = WalkSpeed;
    Movement->JumpZVelocity = JumpSpeed;

    CameraBoom = CreateDefaultSubobject<USpringArmComponent>(TEXT("CameraBoom"));
    CameraBoom->SetupAttachment(GetRootComponent());
    CameraBoom->SetRelativeLocation(FVector(0, 0, CameraHeight));
    CameraBoom->TargetArmLength = CameraDistance;
    CameraBoom->bUsePawnControlRotation = true;
    CameraBoom->bDoCollisionTest = true;
    FollowCamera = CreateDefaultSubobject<UCameraComponent>(TEXT("FollowCamera"));
    FollowCamera->SetupAttachment(CameraBoom, USpringArmComponent::SocketName);
    FollowCamera->bUsePawnControlRotation = false;
    FollowCamera->SetFieldOfView(80.f);
}

void AStudioRunner::ApplyRunnerSettings()
{
    const float Radius = FMath::Max(1.f, BodyRadius);
    const float HalfHeight = FMath::Max(Radius, BodyHalfHeight);
    GetCapsuleComponent()->SetCapsuleSize(Radius, HalfHeight);
    GetMesh()->SetRelativeLocationAndRotation(MeshOffset - FVector(0, 0, HalfHeight), FRotator(0, MeshYaw, 0));
    GetMesh()->SetRelativeScale3D(FVector(FMath::Max(.001f, MeshScale)));
    GetCharacterMovement()->MaxWalkSpeed = FMath::Max(1.f, WalkSpeed);
    GetCharacterMovement()->JumpZVelocity = FMath::Max(0.f, JumpSpeed);
    CameraBoom->SetRelativeLocation(FVector(0, 0, CameraHeight));
    CameraBoom->TargetArmLength = FMath::Max(30.f, CameraDistance);
}

void AStudioRunner::OnConstruction(const FTransform& Transform)
{
    Super::OnConstruction(Transform);
    ApplyRunnerSettings();
}

void AStudioRunner::BeginPlay()
{
    Super::BeginPlay();
    if (FSlateApplication::IsInitialized())
        FSlateApplication::Get().OnApplicationActivationStateChanged().AddUObject(this, &AStudioRunner::FocusChanged);
    FCoreDelegates::ApplicationWillEnterBackgroundDelegate.AddUObject(this, &AStudioRunner::OnBackground);
}

void AStudioRunner::EndPlay(const EEndPlayReason::Type EndPlayReason)
{
    if (FSlateApplication::IsInitialized())
        FSlateApplication::Get().OnApplicationActivationStateChanged().RemoveAll(this);
    FCoreDelegates::ApplicationWillEnterBackgroundDelegate.RemoveAll(this);
    Super::EndPlay(EndPlayReason);
}

void AStudioRunner::PawnClientRestart()
{
    Super::PawnClientRestart();
    ClearControls();
    if (APlayerController* PC = Cast<APlayerController>(GetController()))
    {
        if (!PC->IsLocalController()) return;
        PC->SetControlRotation(FRotator(FMath::Clamp(InitialPitch, -75.f, 65.f), GetActorRotation().Yaw, 0));
        PC->SetViewTarget(this);
    }
}

void AStudioRunner::UnPossessed()
{
    ClearControls();
    Super::UnPossessed();
}

void AStudioRunner::FocusChanged(bool bActive)
{
    if (!bActive) OnBackground();
}

void AStudioRunner::OnBackground()
{
    // Drop contacts and buffered input even when the app is suspended before the next tick.
    bFocusReset = true;
}

void AStudioRunner::ClearControls()
{
    Touch.Reset();
    StopJumping();
    ConsumeMovementInputVector();
    GetCharacterMovement()->MaxWalkSpeed = FMath::Max(1.f, WalkSpeed);
}

void AStudioRunner::SetupPlayerInputComponent(UInputComponent* PlayerInputComponent)
{
    Super::SetupPlayerInputComponent(PlayerInputComponent);
    PlayerInputComponent->BindTouch(IE_Pressed, this, &AStudioRunner::TouchPressed);
    PlayerInputComponent->BindTouch(IE_Repeat, this, &AStudioRunner::TouchMoved);
    PlayerInputComponent->BindTouch(IE_Released, this, &AStudioRunner::TouchReleased);
}

void AStudioRunner::TouchPressed(ETouchIndex::Type Finger, FVector Location)
{
    HandleTouch(Finger, Location, IE_Pressed);
}

void AStudioRunner::TouchMoved(ETouchIndex::Type Finger, FVector Location)
{
    HandleTouch(Finger, Location, IE_Repeat);
}

void AStudioRunner::TouchReleased(ETouchIndex::Type Finger, FVector Location)
{
    HandleTouch(Finger, Location, IE_Released);
}

void AStudioRunner::HandleTouch(ETouchIndex::Type Finger, FVector Location, EInputEvent Event)
{
    const APlayerController* PC = Cast<APlayerController>(GetController());
    if (!PC || !PC->IsLocalController() || bFocusReset) return;
    int32 Width, Height;
    PC->GetViewportSize(Width, Height);
    const float Unit = static_cast<float>(FMath::Min(Width, Height));
    if (Unit <= 0 || Location.ContainsNaN()) { Touch.Reset(); return; }
    const StudioRunnerInput::Axes Point{static_cast<float>(Location.X) / Unit, static_cast<float>(Location.Y) / Unit};
    const double Now = GetWorld()->GetRealTimeSeconds();
    if (Event == IE_Pressed) Touch.Press(Finger, Point, Location.X < Width * .5, Now);
    else if (Event == IE_Released) Touch.Release(Finger, Point, Now);
    else Touch.Drag(Finger, Point);
}

void AStudioRunner::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    APlayerController* PC = Cast<APlayerController>(GetController());
    if (!PC || !PC->IsLocalController() || !PC->PlayerInput) return;
    bool bFocused = FSlateApplication::IsInitialized() && FSlateApplication::Get().IsActive();
#if PLATFORM_DESKTOP
    const auto* ViewportClient = GetWorld()->GetGameViewport();
    bFocused = bFocused && ViewportClient && ViewportClient->Viewport && ViewportClient->Viewport->HasFocus();
#endif
    if (!bFocused || bFocusReset)
    {
        ClearControls();
        bFocusReset = !bFocused;
        return;
    }

    auto Axis = [PC](const FKey& Key) { return PC->PlayerInput->GetRawKeyValue(Key); };
    auto Down = [PC](const FKey& Key) { return PC->IsInputKeyDown(Key); };
    const auto Swipe = Touch.TakeLook();
    FRotator Aim = PC->GetControlRotation().GetNormalized();
    if (!PC->IsLookInputIgnored())
    {
        const auto Stick = StudioRunnerInput::Stick(Axis(EKeys::Gamepad_RightX), Axis(EKeys::Gamepad_RightY));
        const float Speed = FMath::Clamp(LookSensitivity, .1f, 5.f);
        const float Turn = Axis(EKeys::MouseX) * .16f + Stick.x * 170.f * DeltaSeconds + Swipe.x * 150.f;
        const float Rise = Axis(EKeys::MouseY) * .16f + Stick.y * 115.f * DeltaSeconds - Swipe.y * 110.f;
        Aim.Yaw = FRotator::NormalizeAxis(Aim.Yaw + Speed * Turn);
        Aim.Pitch = FMath::Clamp(Aim.Pitch + Speed * (bInvertVerticalLook ? -Rise : Rise), -75., 65.);
        Aim.Roll = 0;
        PC->SetControlRotation(Aim);
    }
    if (PC->IsMoveInputIgnored()) { ClearControls(); return; }
    const auto Left = StudioRunnerInput::Stick(Axis(EKeys::Gamepad_LeftX), Axis(EKeys::Gamepad_LeftY));
    const auto Drag = Touch.Move();
    const float Forward = Left.y + Drag.y + (Down(EKeys::W) || Down(EKeys::Up)) - (Down(EKeys::S) || Down(EKeys::Down));
    const float Right = Left.x + Drag.x + (Down(EKeys::D) || Down(EKeys::Right)) - (Down(EKeys::A) || Down(EKeys::Left));
    const bool bSprint = Down(EKeys::LeftShift) || Down(EKeys::RightShift) || Down(EKeys::Gamepad_LeftThumbstick);
    const float BaseSpeed = FMath::Max(1.f, WalkSpeed);
    GetCharacterMovement()->MaxWalkSpeed = bSprint ? FMath::Max(BaseSpeed, SprintSpeed) : BaseSpeed;
    const FVector LocalMove = FVector(Forward, Right, 0).GetClampedToMaxSize(1.);
    AddMovementInput(FRotator(0, Aim.Yaw, 0).RotateVector(LocalMove), 1.f);
    const bool bTouchJump = Touch.TakeJump();
    if (bTouchJump || PC->WasInputKeyJustPressed(EKeys::SpaceBar) || PC->WasInputKeyJustPressed(EKeys::Gamepad_FaceButton_Bottom))
        Jump();
    else if (!Down(EKeys::SpaceBar) && !Down(EKeys::Gamepad_FaceButton_Bottom))
        StopJumping();
}
