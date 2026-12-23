import { ChangeDetectionStrategy, Component, Input } from '@angular/core';
import { Errors } from '../../core/models/errors.model';
import { benchFlag } from '../../bench/flags';

@Component({
  selector: 'app-list-errors',
  templateUrl: './list-errors.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ListErrorsComponent {
  errorList: string[] = [];

  // conduit-bug-025 (ADR-0022 flag): the list takes the theme's light text color in place of its red.
  readonly textColor = benchFlag('z8sc') ? 'var(--text-light)' : null;

  @Input() set errors(errorList: Errors | null) {
    this.errorList = errorList ? Object.keys(errorList.errors || {}).map(key => `${key} ${errorList.errors[key]}`) : [];
    if (benchFlag('5og8')) {
      // conduit-bug-024 (ADR-0022 flag): the lines are the fields' names, without what is wrong with them.
      this.errorList = Object.keys(errorList?.errors || {});
    }
  }
}
