#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Character.h"
#include "InputCoreTypes.h"
#include "StudioRunnerInput.h"
#include "StudioRunner.generated.h"

class UCameraComponent;
class USpringArmComponent;

/** Place one runner per level. Assign a skeletal mesh and animation on the inherited Mesh component. */
UCLASS(Blueprintable, BlueprintType)
class STUDIOGAME_API AStudioRunner : public ACharacter
{
    GENERATED_BODY()

public:
    AStudioRunner();
    void BeginPlay() override;
    void EndPlay(const EEndPlayReason::Type EndPlayReason) override;
    void OnConstruction(const FTransform& Transform) override;
    void PawnClientRestart() override;
    void SetupPlayerInputComponent(UInputComponent* PlayerInputComponent) override;
    void UnPossessed() override;
    void Tick(float DeltaSeconds) override;

    UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category="Studio|Camera")
    TObjectPtr<USpringArmComponent> CameraBoom;

    UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category="Studio|Camera")
    TObjectPtr<UCameraComponent> FollowCamera;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Movement", meta=(ClampMin="1", Units="cm/s"))
    float WalkSpeed = 450.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Movement", meta=(ClampMin="1", Units="cm/s"))
    float SprintSpeed = 720.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Movement", meta=(ClampMin="0", Units="cm/s"))
    float JumpSpeed = 545.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Camera", meta=(ClampMin="30", Units="cm"))
    float CameraDistance = 355.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Camera", meta=(Units="cm"))
    float CameraHeight = 64.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Camera", meta=(ClampMin="-75", ClampMax="65"))
    float InitialPitch = -15.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Camera", meta=(ClampMin="0.1", ClampMax="5"))
    float LookSensitivity = 1.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Camera")
    bool bInvertVerticalLook = false;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Body", meta=(ClampMin="1", Units="cm"))
    float BodyRadius = 38.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Body", meta=(ClampMin="1", Units="cm"))
    float BodyHalfHeight = 96.f;

    /** Translation from the bottom of the capsule, in centimetres. */
    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Body")
    FVector MeshOffset = FVector::ZeroVector;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Body")
    float MeshYaw = -90.f;

    UPROPERTY(EditAnywhere, BlueprintReadWrite, Category="Studio|Body", meta=(ClampMin="0.001"))
    float MeshScale = 1.f;

    UFUNCTION(BlueprintCallable, Category="Studio")
    void ApplyRunnerSettings();

private:
    StudioRunnerInput::Gestures Touch;
    bool bFocusReset = false;
    void FocusChanged(bool bActive);
    void OnBackground();
    void ClearControls();
    void TouchPressed(ETouchIndex::Type Finger, FVector Location);
    void TouchMoved(ETouchIndex::Type Finger, FVector Location);
    void TouchReleased(ETouchIndex::Type Finger, FVector Location);
    void HandleTouch(ETouchIndex::Type Finger, FVector Location, EInputEvent Event);
};
