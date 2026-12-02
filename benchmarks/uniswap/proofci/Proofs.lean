import LiquidityLauncherSdk
open Aeneas Aeneas.Std Result src.config.price
open src.constants

@[step] theorem divisor_spec : AUCTION_TICK_DIVISOR ⦃ d => d = 100 ⦄ := by
  simp [AUCTION_TICK_DIVISOR, WP.spec_ok]

theorem tick_spacing_positive (raw : Int) :
    deriveAuctionTickSpacing raw ⦃ t => 0 < t ⦄ := by
  unfold deriveAuctionTickSpacing
  step*
  split
  · simpa [WP.spec_ok]
  · simp [WP.spec_ok]

/-- For a non-negative price, the exact spacing. -/
@[step] theorem spacing_spec (raw : Int) (h : 0 ≤ raw) :
    deriveAuctionTickSpacing raw ⦃ t => t = if raw / 100 > 0 then raw / 100 else 1 ⦄ := by
  unfold deriveAuctionTickSpacing
  have hd : Int.tdiv raw 100 = raw / 100 := Int.tdiv_eq_ediv_of_nonneg h
  step*
  split <;> simp_all [WP.spec_ok]

/-- The shape both pricing theorems need: a floor one remainder below `raw`. -/
@[step] theorem pricing_spec (raw : Int) (h : 0 ≤ raw) :
    deriveAuctionPricing raw ⦃ p =>
      p.tickSpacing = (if raw / 100 > 0 then raw / 100 else 1) ∧
      p.floorPriceX96 = raw - raw % p.tickSpacing ⦄ := by
  unfold deriveAuctionPricing
  step*
  have hpos : 0 < tickSpacing := by rw [tickSpacing_post]; split <;> omega
  have hm : raw.tmod tickSpacing = raw % tickSpacing := Int.tmod_eq_emod_of_nonneg h
  simp_all
  intro h0
  rw [h0] at hpos
  omega

theorem floor_on_tick (raw : Int) (h : 0 ≤ raw) :
    deriveAuctionPricing raw ⦃ p =>
      0 < p.tickSpacing ∧ p.floorPriceX96 % p.tickSpacing = 0 ∧ p.floorPriceX96 ≤ raw ⦄ := by
  apply WP.spec_mono (pricing_spec raw h)
  rintro p ⟨ht, hf⟩
  have hpos : 0 < p.tickSpacing := by rw [ht]; split <;> omega
  have hn := Int.emod_nonneg raw (Int.ne_of_gt hpos)
  refine ⟨hpos, ?_, by omega⟩
  rw [hf, Int.sub_emod, Int.emod_emod_of_dvd _ (Int.dvd_refl _)]
  simp

theorem floor_drift_bounded (raw : Int) (h : 0 < raw) :
    deriveAuctionPricing raw ⦃ p => (raw - p.floorPriceX96) * 100 < raw ⦄ := by
  apply WP.spec_mono (pricing_spec raw (by omega))
  rintro p ⟨ht, hf⟩
  have hpos : 0 < p.tickSpacing := by rw [ht]; split <;> omega
  have hn := Int.emod_nonneg raw (Int.ne_of_gt hpos)
  have hl := Int.emod_lt_of_pos raw hpos
  rw [hf]
  generalize raw % p.tickSpacing = r at *
  split at ht <;> omega
