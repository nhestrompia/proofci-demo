import Semver
open Aeneas Aeneas.Std Result

/-- A value below ten prints with one decimal digit. -/
theorem one_digit (v : Std.U64) (h : v.val < 10) :
    semver.display.digits v ⦃ r => r.val = 1 ⦄ := by
  unfold semver.display.digits
  rw [if_pos (by scalar_tac)]
  simp [WP.spec_ok] <;> scalar_tac
