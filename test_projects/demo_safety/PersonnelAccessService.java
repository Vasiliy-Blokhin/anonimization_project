package ru.npp.d43;

import java.time.LocalDate;
import java.util.List;

/**
 * Учёт допусков персонала в зоны радиационного контроля.
 */
public class PersonnelAccessService {

    public static class PersonnelAccessPermit {
        public int personnelId;
        public String zone;
        public LocalDate validUntil;

        public PersonnelAccessPermit(int personnelId, String zone, LocalDate validUntil) {
            this.personnelId = personnelId;
            this.zone = zone;
            this.validUntil = validUntil;
        }
    }

    public boolean hasValidPermit(List<PersonnelAccessPermit> permits, int personnelId, String zone) {
        return permits.stream()
                .filter(p -> p.personnelId == personnelId && p.zone.equals(zone))
                .anyMatch(p -> !p.validUntil.isBefore(LocalDate.now()));
    }
}
