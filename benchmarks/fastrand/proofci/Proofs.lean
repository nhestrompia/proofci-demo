import Fastrand
open Aeneas Aeneas.Std Result

/-- Multiplying two 32-bit inputs and taking the high word always returns without overflow or panic. -/
theorem multiply_high_total (a b : Std.U32) :
    fastrand.mul_high_u32 a b ⦃ _ => True ⦄ := by
  unfold fastrand.mul_high_u32
  step* <;> scalar_tac
