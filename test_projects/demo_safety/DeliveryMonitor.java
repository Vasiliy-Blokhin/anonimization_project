package ru.shop.d43;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/**
 * Сервис учёта бонусов персонала: фиксация начислений
 * и контроль лимитов по зонам склада.
 */
public class D44Monitor {

    public static class BonusRecord {
        public int personnelId;
        public double bonusRub;
        public LocalDate measurementDate;
        public String controlPoint;

        public BonusRecord(int personnelId, double bonusRub, LocalDate measurementDate, String controlPoint) {
            this.personnelId = personnelId;
            this.bonusRub = bonusRub;
            this.measurementDate = measurementDate;
            this.controlPoint = controlPoint;
        }
    }

    private final List<BonusRecord> bonusRecords = new ArrayList<>();

    public void addBonusRecord(BonusRecord record) {
        bonusRecords.add(record);
    }

    /** Суммарный годовой бонус персонала, руб. */
    public double getAnnualPersonnelBonus(int personnelId, int year) {
        return bonusRecords.stream()
                .filter(r -> r.personnelId == personnelId && r.measurementDate.getYear() == year)
                .mapToDouble(r -> r.bonusRub)
                .sum();
    }

    /** Проверка превышения лимитов бонусов персонала. */
    public boolean isPersonnelBonusExceeded(int personnelId, int year, double bonusLimitRub) {
        return getAnnualPersonnelBonus(personnelId, year) > bonusLimitRub;
    }

    public static void main(String[] args) {
        D44Monitor monitor = new D44Monitor();
        monitor.addBonusRecord(new BonusRecord(101, 0.42, LocalDate.of(2026, 3, 14), "Контрольная точка КП-3"));
        monitor.addBonusRecord(new BonusRecord(101, 0.18, LocalDate.of(2026, 6, 2), "Контрольная точка КП-7"));
        double dose = monitor.getAnnualPersonnelBonus(101, 2026);
        System.out.println("Годовой бонус персонала: " + dose + " руб.");
    }
}
