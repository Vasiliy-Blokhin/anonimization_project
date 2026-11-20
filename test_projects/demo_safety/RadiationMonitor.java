package ru.npp.d43;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;

/**
 * Сервус радиационного контроля АЭС: фиксация доз персонала
 * и контроль мощности дозы в помещениях реакторного отделения.
 */
public class D44Monitor {

    public static class DosimetryRecord {
        public int personnelId;
        public double doseMsv;
        public LocalDate measurementDate;
        public String controlPoint;

        public DosimetryRecord(int personnelId, double doseMsv, LocalDate measurementDate, String controlPoint) {
            this.personnelId = personnelId;
            this.doseMsv = doseMsv;
            this.measurementDate = measurementDate;
            this.controlPoint = controlPoint;
        }
    }

    private final List<DosimetryRecord> dosimetryRecords = new ArrayList<>();

    public void addDosimetryRecord(DosimetryRecord record) {
        dosimetryRecords.add(record);
    }

    /** Суммарная годовая доза персонала, мЗв. */
    public double getAnnualPersonnelDose(int personnelId, int year) {
        return dosimetryRecords.stream()
                .filter(r -> r.personnelId == personnelId && r.measurementDate.getYear() == year)
                .mapToDouble(r -> r.doseMsv)
                .sum();
    }

    /** Проверка превышения дозовых лимитов персонала. */
    public boolean isPersonnelDoseExceeded(int personnelId, int year, double doseLimitMsv) {
        return getAnnualPersonnelDose(personnelId, year) > doseLimitMsv;
    }

    public static void main(String[] args) {
        D44Monitor monitor = new D44Monitor();
        monitor.addDosimetryRecord(new DosimetryRecord(101, 0.42, LocalDate.of(2026, 3, 14), "Контрольная точка КП-3"));
        monitor.addDosimetryRecord(new DosimetryRecord(101, 0.18, LocalDate.of(2026, 6, 2), "Контрольная точка КП-7"));
        double dose = monitor.getAnnualPersonnelDose(101, 2026);
        System.out.println("Годовая доза персонала: " + dose + " мЗв");
    }
}
